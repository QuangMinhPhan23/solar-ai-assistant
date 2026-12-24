"""Web chat page for the assistant, and the small JSON API behind it.

    uvicorn app.web:app --port 8000

With DEMO_PASSWORD set, the page and the API ask for it (any user name). Each chat keeps its
history on the server, in memory, so a restart starts every chat afresh. A daily question limit
across all visitors and a per-chat limit cap what the demo can spend.
"""

from __future__ import annotations

import logging
import re
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from markdown_it import MarkdownIt
from pydantic import BaseModel, Field

from app.agent import AgentResult, run_agent
from app.config import Settings, get_settings

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent / "static"
MAX_SESSIONS = 500
SESSION_IDLE_SECONDS = 2 * 60 * 60
BASIC_AUTH = HTTPBasic(auto_error=False)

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
    turns_left: int


@dataclass
class Session:
    history: list[dict[str, Any]] = field(default_factory=list)
    turns: int = 0
    last_used: float = field(default_factory=time.monotonic)
    lock: threading.Lock = field(default_factory=threading.Lock)


class Store:
    """In-memory chats plus the daily question counter."""

    def __init__(self) -> None:
        self._sessions: OrderedDict[str, Session] = OrderedDict()
        self._lock = threading.Lock()
        self._day = date.today()
        self._questions_today = 0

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

    def take_question(self, daily_limit: int) -> bool:
        """Count one question against today's limit; False when the limit is reached."""
        with self._lock:
            today = date.today()
            if today != self._day:
                self._day, self._questions_today = today, 0
            if self._questions_today >= daily_limit:
                return False
            self._questions_today += 1
            return True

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


def create_app(
    settings: Settings | None = None,
    answer: Callable[[list[dict[str, Any]]], AgentResult] = run_agent,
) -> FastAPI:
    """The web app. answer(history) runs the agent; tests pass a fake one."""
    settings = settings or get_settings()
    store = Store()
    app = FastAPI(title="Solar AI Assistant", docs_url=None, redoc_url=None, openapi_url=None)

    def require_password(
        credentials: Annotated[HTTPBasicCredentials | None, Depends(BASIC_AUTH)],
    ) -> None:
        if settings.demo_password is None:
            return
        expected = settings.demo_password.get_secret_value().encode()
        given = (credentials.password if credentials else "").encode()
        if not secrets.compare_digest(given, expected):
            raise HTTPException(
                status_code=401,
                detail="Password required.",
                headers={"WWW-Authenticate": 'Basic realm="Solar AI Assistant"'},
            )

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Callable) -> Any:
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        return response

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/", dependencies=[Depends(require_password)], include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.post("/api/chat", dependencies=[Depends(require_password)])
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
            if not store.take_question(settings.demo_daily_question_limit):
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
                turns_left=settings.demo_session_turn_limit - session.turns,
            )
        finally:
            session.lock.release()

    # The page's CSS and script hold no data, so they are served without the password.
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


app = create_app()
