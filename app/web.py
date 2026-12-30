"""Web chat page for the assistant, and the small JSON API behind it.

    uvicorn app.web:app --port 8000

With DEMO_PASSWORD set, the page and the API ask for it (any user name). Each chat keeps its
history on the server, in memory, so a restart starts every chat afresh. A daily question limit
across all visitors and a per-chat limit cap what the demo can spend.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from markdown_it import MarkdownIt
from pydantic import BaseModel, Field

from app.agent import AgentResult, run_agent
from app.charts import Chart, chart_for
from app.config import Settings, get_settings
from app.database import fetch_one
from app.tools.common import get_data_range

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"
TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"
MAX_SESSIONS = 500
SESSION_IDLE_SECONDS = 2 * 60 * 60
SESSION_COOKIE = "session"
SESSION_SECONDS = 7 * 24 * 60 * 60

# Raw HTML in an answer is shown as text, never run. Tables are on, as answers use them.
markdown = MarkdownIt("commonmark", {"html": False}).enable("table")

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


class ChatRequest(BaseModel):
    question: str
    session_id: str | None = None


class ChatResponse(BaseModel):
    session_id: str
    answer_html: str
    tools_used: list[str] = Field(description="Tool names in call order, without repeats.")
    suggestions: list[str] = Field(description="Follow-up questions, shown as buttons.")
    chart: Chart | None = Field(default=None, description="Bar chart of the breakdown, if any.")
    turns_left: int


@dataclass
class Session:
    history: list[dict[str, Any]] = field(default_factory=list)
    turns: int = 0
    last_used: float = field(default_factory=time.monotonic)
    lock: threading.Lock = field(default_factory=threading.Lock)


class Store:
    """In-memory chats."""

    def __init__(self) -> None:
        self._sessions: OrderedDict[str, Session] = OrderedDict()
        self._lock = threading.Lock()

    def session(self, session_id: str | None) -> tuple[str, Session]:
        with self._lock:
            self._drop_idle()
            if session_id and session_id in self._sessions:
                self._sessions.move_to_end(session_id)
                return session_id, self._sessions[session_id]
            new_id = secrets.token_urlsafe(16)
            self._sessions[new_id] = Session()
            while len(self._sessions) > MAX_SESSIONS:
                self._sessions.popitem(last=False)
            return new_id, self._sessions[new_id]

    def _drop_idle(self) -> None:
        cutoff = time.monotonic() - SESSION_IDLE_SECONDS
        for key in [k for k, s in self._sessions.items() if s.last_used < cutoff]:
            del self._sessions[key]


SUGGESTION_HEADING = re.compile(r"^\W*suggested questions\W*$", re.IGNORECASE)
SUGGESTION_ITEM = re.compile(r"^\s*(?:[-*\u2022]|\d+[.)])\s+(.+?)\s*$")


def split_suggestions(answer: str) -> tuple[str, list[str]]:
    """The answer without its closing "Suggested questions" list, and that list's questions.

    The agent ends each answer with such a list; the page shows it as buttons. An answer
    without one, or with a heading and no questions, comes back unchanged.
    """
    lines = answer.strip().splitlines()
    for index in range(len(lines) - 1, -1, -1):
        if SUGGESTION_HEADING.match(lines[index]):
            items = [SUGGESTION_ITEM.match(line) for line in lines[index + 1 :] if line.strip()]
            if items and all(items):
                body = "\n".join(lines[:index]).strip()
                return body, [item.group(1).strip("* ") for item in items]
            break
    return answer.strip(), []


def tools_used(result: AgentResult) -> list[str]:
    seen: list[str] = []
    for call in result.tool_calls:
        if call.name not in seen:
            seen.append(call.name)
    return seen


# ---------------------------------------------------------------- daily question limit

COUNT_QUESTION = """
INSERT INTO demo_usage (day, questions) VALUES (%(day)s, 1)
ON CONFLICT (day) DO UPDATE SET questions = demo_usage.questions + 1
    WHERE demo_usage.questions < %(limit)s
RETURNING questions
"""


def utc_today() -> date:
    return datetime.now(UTC).date()


def database_question_counter(daily_limit: int) -> bool:
    """Count one question against today's limit in the database; False once it is reached.

    One atomic statement, so the count holds across restarts and parallel requests.
    """
    if daily_limit <= 0:
        return False
    row = fetch_one(COUNT_QUESTION, {"day": utc_today(), "limit": daily_limit})
    return row is not None


class MemoryQuestionCounter:
    """The same limit kept in memory, for tests and for running without the table."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._day = utc_today()
        self._count = 0

    def __call__(self, daily_limit: int) -> bool:
        with self._lock:
            today = utc_today()
            if today != self._day:
                self._day, self._count = today, 0
            if self._count >= daily_limit:
                return False
            self._count += 1
            return True


# ---------------------------------------------------------------- wrong password blocking


class LoginThrottle:
    """Blocks an address after MAX_FAILURES wrong passwords within WINDOW_SECONDS."""

    MAX_FAILURES = 10
    WINDOW_SECONDS = 15 * 60
    MAX_ADDRESSES = 10_000

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._failures: OrderedDict[str, list[float]] = OrderedDict()
        self._lock = threading.Lock()

    def _recent(self, address: str) -> list[float]:
        cutoff = self._clock() - self.WINDOW_SECONDS
        times = [t for t in self._failures.get(address, []) if t > cutoff]
        if times:
            self._failures[address] = times
        else:
            self._failures.pop(address, None)
        return times

    def is_blocked(self, address: str) -> bool:
        with self._lock:
            return len(self._recent(address)) >= self.MAX_FAILURES

    def record_failure(self, address: str) -> None:
        with self._lock:
            times = self._recent(address)
            times.append(self._clock())
            self._failures[address] = times
            self._failures.move_to_end(address)
            while len(self._failures) > self.MAX_ADDRESSES:
                self._failures.popitem(last=False)

    def clear(self, address: str) -> None:
        with self._lock:
            self._failures.pop(address, None)


def client_address(request: Request) -> str:
    """The visitor's address. Fly's proxy sets Fly-Client-IP; locally it is the socket peer."""
    forwarded = request.headers.get("fly-client-ip", "").strip()
    if forwarded:
        return forwarded
    return request.client.host if request.client else "unknown"


# ---------------------------------------------------------------- sign in


def signing_key(settings: Settings) -> bytes:
    """Cookies are signed with a key made from the password, so a new password signs everyone
    out."""
    password = settings.demo_password.get_secret_value() if settings.demo_password else ""
    return hashlib.sha256(b"solar-session-v1:" + password.encode()).digest()


def make_session_token(key: bytes, now: float) -> str:
    expiry = str(int(now) + SESSION_SECONDS)
    return f"{expiry}.{hmac.new(key, expiry.encode(), hashlib.sha256).hexdigest()}"


def session_token_valid(key: bytes, token: str, now: float) -> bool:
    expiry, _, signature = token.partition(".")
    if not expiry.isdigit():
        return False
    expected = hmac.new(key, expiry.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature, expected) and int(expiry) > now


def is_https(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"


def data_period() -> str:
    """'data from 1 Jan 2024 to 23 Aug 2025', or "" when the database can't be reached."""
    try:
        data = get_data_range()
    except Exception:
        log.warning("data range unavailable for the page header")
        return ""
    if data is None:
        return ""
    return f"data from {data.first_ts:%-d %b %Y} to {data.last_ts:%-d %b %Y}"


def render(template: str, settings: Settings, **html: str) -> str:
    """A page from app/templates with the plant's details filled in (escaped).

    html holds extra pieces that are already HTML, built in this module.
    """
    place = f"{settings.plant_name}, {settings.plant_short_location}"
    values = {
        "plant_line": escape(place),
        "source_link": (
            f'<a href="{escape(settings.data_source_url)}" rel="noopener">'
            f"{escape(settings.data_source_name)}</a>"
        ),
        **html,
    }
    page = (TEMPLATE_DIR / template).read_text(encoding="utf-8")
    for key, value in values.items():
        page = page.replace("{{" + key + "}}", value)
    return page


def index_html(settings: Settings, period: str) -> HTMLResponse:
    parts = [f"{settings.plant_name}, {settings.plant_short_location}"]
    parts.append(f"{settings.dc_capacity_kwp:,} kW")
    if period:
        parts.append(period)
    line = " &middot; ".join(escape(part) for part in parts)
    return HTMLResponse(render("index.html", settings, plant_line=line))


def login_html(settings: Settings, message: str = "", status_code: int = 200) -> HTMLResponse:
    """The sign-in page. message is one of this module's fixed strings, never user input."""
    page = render("login.html", settings)
    note = f'<p class="error" role="alert">{message}</p>' if message else ""
    return HTMLResponse(page.replace("<!--message-->", note), status_code=status_code)


def create_app(
    settings: Settings | None = None,
    answer: Callable[[list[dict[str, Any]]], AgentResult] = run_agent,
    count_question: Callable[[int], bool] = database_question_counter,
    period: Callable[[], str] = data_period,
) -> FastAPI:
    """The web app. answer(history) runs the agent and count_question(limit) counts one
    question against the daily limit; tests pass fakes for both."""
    settings = settings or get_settings()
    store = Store()
    throttle = LoginThrottle()
    app = FastAPI(title="Solar AI Assistant", docs_url=None, redoc_url=None, openapi_url=None)

    def signed_in(request: Request) -> bool:
        if settings.demo_password is None:
            return True
        token = request.cookies.get(SESSION_COOKIE, "")
        return session_token_valid(signing_key(settings), token, time.time())

    def require_sign_in(request: Request) -> None:
        if not signed_in(request):
            raise HTTPException(status_code=401, detail="Please sign in again.")

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Callable) -> Any:
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        return response

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/", include_in_schema=False, response_model=None)
    def index(request: Request) -> HTMLResponse | RedirectResponse:
        if not signed_in(request):
            return RedirectResponse("/login", status_code=303)
        return index_html(settings, period())

    @app.get("/login", include_in_schema=False, response_model=None)
    def login_page(request: Request) -> HTMLResponse | RedirectResponse:
        if settings.demo_password is None or signed_in(request):
            return RedirectResponse("/", status_code=303)
        return login_html(settings)

    @app.post("/login", include_in_schema=False, response_model=None)
    async def login(request: Request) -> HTMLResponse | RedirectResponse:
        if settings.demo_password is None:
            return RedirectResponse("/", status_code=303)
        address = client_address(request)
        if throttle.is_blocked(address):
            return login_html(settings, "Too many wrong passwords. Try again in 15 minutes.", 429)
        form = parse_qs((await request.body())[:4096].decode("utf-8", "replace"))
        given = (form.get("password") or [""])[0].encode()
        expected = settings.demo_password.get_secret_value().encode()
        if not secrets.compare_digest(given, expected):
            throttle.record_failure(address)
            return login_html(settings, "Wrong password. Please try again.", 401)
        throttle.clear(address)
        response = RedirectResponse("/", status_code=303)
        response.set_cookie(
            SESSION_COOKIE,
            make_session_token(signing_key(settings), time.time()),
            max_age=SESSION_SECONDS,
            httponly=True,
            samesite="strict",
            secure=is_https(request),
        )
        return response

    @app.post("/logout", include_in_schema=False)
    def logout() -> RedirectResponse:
        response = RedirectResponse("/login", status_code=303)
        response.delete_cookie(SESSION_COOKIE)
        return response

    @app.post("/api/chat", dependencies=[Depends(require_sign_in)])
    def chat(request: ChatRequest) -> ChatResponse:
        question = request.question.strip()
        if not question:
            raise HTTPException(status_code=400, detail="Type a question first.")
        if len(question) > settings.demo_max_question_chars:
            raise HTTPException(
                status_code=400,
                detail=f"Questions can be up to {settings.demo_max_question_chars} characters.",
            )
        session_id, session = store.session(request.session_id)
        if not session.lock.acquire(blocking=False):
            raise HTTPException(status_code=409, detail="Wait for the last answer to finish.")
        try:
            if session.turns >= settings.demo_session_turn_limit:
                raise HTTPException(
                    status_code=429, detail="This chat is full. Start a new chat to keep going."
                )
            try:
                allowed = count_question(settings.demo_daily_question_limit)
            except Exception:
                log.exception("question counter failed")
                raise HTTPException(
                    status_code=503,
                    detail="The assistant couldn't answer just now. Please try again.",
                ) from None
            if not allowed:
                raise HTTPException(
                    status_code=429,
                    detail="The demo has reached its question limit for today. Try tomorrow.",
                )
            history = [*session.history, {"role": "user", "content": question}]
            try:
                result = answer(history)
            except Exception:
                log.exception("agent failed")
                raise HTTPException(
                    status_code=503,
                    detail="The assistant couldn't answer just now. Please try again.",
                ) from None
            session.history = result.messages
            session.turns += 1
            session.last_used = time.monotonic()
            body, suggestions = split_suggestions(result.answer)
            return ChatResponse(
                session_id=session_id,
                answer_html=markdown.render(body),
                tools_used=tools_used(result),
                suggestions=suggestions,
                chart=chart_for(result),
                turns_left=settings.demo_session_turn_limit - session.turns,
            )
        finally:
            session.lock.release()

    # The page's CSS and script hold no data, so they are served without the password.
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


app = create_app()
