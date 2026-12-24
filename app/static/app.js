// Chat page: sends a question, shows the answer. The server keeps the chat history.

const chat = document.getElementById("chat");
const form = document.getElementById("ask");
const input = document.getElementById("question");
const send = document.getElementById("send");
const welcome = document.getElementById("welcome");

const TOOL_NAMES = {
  energy: "energy",
  specific_yield: "specific yield",
  performance_ratio: "performance ratio",
  data_quality: "data quality",
  general_stats: "general stats",
  search_documents: "plant documents",
};

let sessionId = null;
let busy = false;

function addMessage(kind, content, isHtml) {
  const row = document.createElement("div");
  row.className = `msg ${kind}`;
  const bubble = document.createElement("div");
  bubble.className = "bubble";
  if (isHtml) {
    bubble.innerHTML = content; // rendered on the server with raw HTML turned off
  } else {
    bubble.textContent = content;
  }
  row.appendChild(bubble);
  chat.appendChild(row);
  row.scrollIntoView({ behavior: "smooth", block: "end" });
  return bubble;
}

function addMeta(bubble, tools) {
  if (!tools.length) return;
  const meta = document.createElement("div");
  meta.className = "meta";
  meta.textContent = "Looked up: " + tools.map((t) => TOOL_NAMES[t] || t).join(", ");
  bubble.appendChild(meta);
}

function addSuggestions(bubble, suggestions) {
  if (!suggestions.length) return;
  const list = document.createElement("div");
  list.className = "suggestions";
  suggestions.forEach((text) => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = text;
    button.addEventListener("click", () => ask(text));
    list.appendChild(button);
  });
  bubble.appendChild(list);
}

async function ask(question) {
  if (busy || !question.trim()) return;
  busy = true;
  send.disabled = true;
  if (welcome) welcome.remove();
  addMessage("user", question, false);
  input.value = "";
  resize();

  const waiting = addMessage("bot", "", false);
  const started = Date.now();
  const status = document.createElement("span");
  status.className = "thinking";
  waiting.appendChild(status);
  const tick = setInterval(() => {
    status.textContent = `Looking it up... ${Math.round((Date.now() - started) / 1000)} s`;
  }, 500);
  status.textContent = "Looking it up...";

  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, session_id: sessionId }),
    });
    const data = await response.json().catch(() => ({}));
    clearInterval(tick);
    waiting.parentElement.remove();
    if (!response.ok) {
      addMessage("bot error", data.detail || "Something went wrong. Please try again.", false);
      return;
    }
    sessionId = data.session_id;
    const bubble = addMessage("bot", data.answer_html, true);
    addSuggestions(bubble, data.suggestions || []);
    addMeta(bubble, data.tools_used || []);
  } catch {
    clearInterval(tick);
    waiting.parentElement.remove();
    addMessage("bot error", "Couldn't reach the server. Check your connection and try again.", false);
  } finally {
    busy = false;
    send.disabled = false;
    input.focus();
  }
}

function resize() {
  input.style.height = "auto";
  input.style.height = `${input.scrollHeight}px`;
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  ask(input.value);
});

input.addEventListener("input", resize);
input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    ask(input.value);
  }
});

document.querySelectorAll(".examples button").forEach((button) => {
  button.addEventListener("click", () => ask(button.textContent));
});

document.getElementById("new-chat").addEventListener("click", () => {
  window.location.reload();
});

input.focus();
