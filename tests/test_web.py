"""The web demo: password, limits, safe rendering and chat history. The agent is faked."""

import json

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.agent import AgentResult, ToolCallRecord
from app.config import Settings
from app.web import (
    LoginThrottle,
    MemoryQuestionCounter,
    create_app,
    database_question_counter,
    split_suggestions,
)


class FakeAgent:
    def __init__(self, answer="**89,490 kWh** in January 2024.", fail=False):
        self.answer = answer
        self.fail = fail
        self.histories = []

    def __call__(self, history):
        self.histories.append(history)
        if self.fail:
            raise RuntimeError("secret internal detail")
        reply = {"role": "assistant", "content": [{"type": "text", "text": self.answer}]}
        calls = [ToolCallRecord("energy", "{}", "{}"), ToolCallRecord("energy", "{}", "{}")]
        return AgentResult(answer=self.answer, messages=[*history, reply], tool_calls=calls)


def make(agent=None, counter=None, **overrides):
    settings = Settings(_env_file=None, **overrides)
    agent = agent or FakeAgent()
    counter = counter or MemoryQuestionCounter()
    app = create_app(settings, answer=agent, count_question=counter, period=lambda: "")
    return TestClient(app), agent


def ask(client, question, session_id=None, auth=None):
    return client.post(
        "/api/chat", json={"question": question, "session_id": session_id}, auth=auth
    )


def test_answer_is_rendered_and_tools_listed_once():
    client, _ = make()
    response = ask(client, "January energy?")
    assert response.status_code == 200
    body = response.json()
    assert "<strong>89,490 kWh</strong>" in body["answer_html"]
    assert body["tools_used"] == ["energy"]
    assert body["session_id"]


def test_raw_html_in_an_answer_is_shown_as_text():
    client, _ = make(FakeAgent(answer="<script>alert(1)</script>\n\n| a |\n|---|\n| 1 |"))
    html = ask(client, "hi").json()["answer_html"]
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert "<table>" in html


def test_history_carries_over_within_a_chat_only():
    client, agent = make()
    first = ask(client, "January energy?").json()
    ask(client, "And February?", session_id=first["session_id"])
    assert len(agent.histories[1]) == 3  # question, answer, follow-up
    assert agent.histories[1][-1] == {"role": "user", "content": "And February?"}
    ask(client, "Fresh start", session_id="unknown-id")
    assert len(agent.histories[2]) == 1


def test_daily_limit_and_chat_limit():
    client, _ = make(demo_daily_question_limit=2)
    assert ask(client, "one").status_code == 200
    assert ask(client, "two").status_code == 200
    third = ask(client, "three")
    assert third.status_code == 429 and "limit" in third.json()["detail"]

    client, _ = make(demo_session_turn_limit=1)
    session_id = ask(client, "one").json()["session_id"]
    full = ask(client, "two", session_id=session_id)
    assert full.status_code == 429 and "new chat" in full.json()["detail"]


def test_bad_questions_are_refused_before_the_agent_runs():
    client, agent = make(demo_max_question_chars=10)
    assert ask(client, "   ").status_code == 400
    assert ask(client, "x" * 11).status_code == 400
    assert agent.histories == []


def test_agent_failure_does_not_leak_details():
    client, _ = make(FakeAgent(fail=True))
    response = ask(client, "hi")
    assert response.status_code == 503
    assert "secret" not in response.text


def test_security_headers_and_no_api_docs():
    client, _ = make()
    response = client.get("/")
    assert "default-src 'self'" in response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"
    assert client.get("/docs").status_code == 404
    assert client.get("/static/app.js").status_code == 200


def test_suggested_questions_are_split_from_the_answer():
    answer = (
        "The plant made 881,332 kWh in 2024.\n\n"
        "Suggested questions:\n- Which month was best in 2024?\n* How does 2025 compare?\n"
    )
    body, suggestions = split_suggestions(answer)
    assert body == "The plant made 881,332 kWh in 2024."
    assert suggestions == ["Which month was best in 2024?", "How does 2025 compare?"]


def test_suggestion_heading_variants_and_no_suggestions():
    body, suggestions = split_suggestions("Done.\n\n**Suggested questions**\n1. Why?\n2. When?")
    assert (body, suggestions) == ("Done.", ["Why?", "When?"])
    assert split_suggestions("Just an answer.") == ("Just an answer.", [])
    assert split_suggestions("Suggested questions:\n") == ("Suggested questions:", [])


def test_chat_returns_suggestions_as_their_own_list():
    agent = FakeAgent(answer="881,332 kWh.\n\nSuggested questions:\n- Best month?")
    client, _ = make(agent)
    body = ask(client, "2024 energy?").json()
    assert body["suggestions"] == ["Best month?"]
    assert "Best month" not in body["answer_html"]


def test_throttle_counts_per_address_and_forgets_after_the_window():
    now = [1000.0]
    throttle = LoginThrottle(clock=lambda: now[0])
    for _ in range(LoginThrottle.MAX_FAILURES):
        throttle.record_failure("1.1.1.1")
    assert throttle.is_blocked("1.1.1.1")
    assert not throttle.is_blocked("2.2.2.2")
    now[0] += LoginThrottle.WINDOW_SECONDS + 1
    assert not throttle.is_blocked("1.1.1.1")


@pytest.mark.db
def test_daily_count_lives_in_the_database_and_survives_a_restart(db_schema):
    assert database_question_counter(2) is True
    assert database_question_counter(2) is True
    assert database_question_counter(2) is False  # a new app process sees the same count
    client, _ = make(counter=database_question_counter, demo_daily_question_limit=2)
    assert ask(client, "one more").status_code == 429


def test_chat_returns_a_chart_when_a_tool_gave_a_breakdown():
    output = {
        "aggregation": "monthly",
        "breakdown": [
            {"period": "2024-01", "energy_kwh": 1, "meter_delta_kwh": 10},
            {"period": "2024-02", "energy_kwh": 2, "meter_delta_kwh": 20},
        ],
    }

    class ChartAgent(FakeAgent):
        def __call__(self, history):
            result = super().__call__(history)
            result.tool_calls = [ToolCallRecord("energy", "{}", json.dumps(output))]
            return result

    client, _ = make(ChartAgent())
    chart = ask(client, "2024 energy?").json()["chart"]
    assert chart["labels"] == ["Jan 2024", "Feb 2024"]
    assert chart["values"] == [10, 20]
    client, _ = make()
    assert ask(client, "hi").json()["chart"] is None


def sign_in(client, password, address=None):
    headers = {"Fly-Client-IP": address} if address else {}
    return client.post(
        "/login", data={"password": password}, headers=headers, follow_redirects=False
    )


def test_sign_in_page_replaces_the_browser_popup():
    client, _ = make(demo_password=SecretStr("sunny"))
    page = client.get("/", follow_redirects=False)
    assert page.status_code == 303 and page.headers["location"] == "/login"
    assert "www-authenticate" not in page.headers
    login = client.get("/login")
    assert login.status_code == 200 and 'type="password"' in login.text
    assert ask(client, "hi").status_code == 401
    assert client.get("/healthz").status_code == 200


def test_right_password_signs_in_with_a_safe_cookie():
    client, _ = make(demo_password=SecretStr("sunny"))
    response = sign_in(client, "sunny")
    assert response.status_code == 303 and response.headers["location"] == "/"
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert client.get("/", follow_redirects=False).status_code == 200
    assert ask(client, "hi").status_code == 200
    client.post("/logout", follow_redirects=False)
    assert ask(client, "hi").status_code == 401


def test_wrong_password_shows_a_message_and_forged_cookies_fail():
    client, _ = make(demo_password=SecretStr("sunny"))
    response = sign_in(client, "guess")
    assert response.status_code == 401 and "wrong password" in response.text.lower()
    client.cookies.set("session", "9999999999.forged")
    assert ask(client, "hi").status_code == 401


def test_changing_the_password_signs_everyone_out():
    first, _ = make(demo_password=SecretStr("sunny"))
    sign_in(first, "sunny")
    cookie = first.cookies.get("session")
    second, _ = make(demo_password=SecretStr("rainy"))
    second.cookies.set("session", cookie)
    assert ask(second, "hi").status_code == 401


def test_wrong_passwords_block_that_address_for_a_while():
    client, _ = make(demo_password=SecretStr("sunny"))
    for _ in range(LoginThrottle.MAX_FAILURES):
        assert sign_in(client, "guess", "9.9.9.9").status_code == 401
    blocked = sign_in(client, "sunny", "9.9.9.9")
    assert blocked.status_code == 429
    assert "too many wrong passwords" in blocked.text.lower()
    assert sign_in(client, "sunny", "8.8.8.8").status_code == 303  # other addresses still work


def test_database_trouble_while_counting_gives_a_friendly_message():
    def broken(limit):
        raise RuntimeError("pool initialization incomplete")

    client, agent = make(counter=broken)
    response = ask(client, "hi")
    assert response.status_code == 503
    assert "try again" in response.json()["detail"].lower()
    assert agent.histories == []


def test_pages_show_the_plant_from_the_settings():
    client, _ = make(
        demo_password=SecretStr("sunny"),
        plant_name="Test Farm",
        plant_short_location="Alice Springs NT",
        data_source_name="Test Source",
        data_source_url="https://example.org/",
    )
    login = client.get("/login").text
    assert "Test Farm, Alice Springs NT" in login and "Desert Gardens" not in login
    assert '<a href="https://example.org/" rel="noopener">Test Source</a>' in login
    sign_in(client, "sunny")
    page = client.get("/").text
    assert "Test Farm, Alice Springs NT" in page and "{{" not in page
    assert client.get("/static/index.html").status_code == 404  # templates are not static files


def test_plant_text_is_escaped_in_the_pages():
    client, _ = make(plant_name="<b>A&B</b>")
    page = client.get("/").text
    assert "&lt;b&gt;A&amp;B&lt;/b&gt;" in page
