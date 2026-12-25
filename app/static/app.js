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

// ---------------------------------------------------------------- chart

const SVG_NS = "http://www.w3.org/2000/svg";

function svg(tag, attrs, parent) {
  const node = document.createElementNS(SVG_NS, tag);
  Object.entries(attrs).forEach(([key, value]) => node.setAttribute(key, value));
  if (parent) parent.appendChild(node);
  return node;
}

function niceStep(max, count) {
  const raw = max / count;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s >= raw);
  return step || raw;
}

function formatValue(value, unit) {
  if (value === null || value === undefined) return "no data";
  const digits = unit === "kWh" ? 0 : unit === "%" ? 1 : 2;
  const text = value.toLocaleString("en-AU", { maximumFractionDigits: digits });
  return unit === "%" ? `${text}%` : `${text} ${unit}`;
}

function formatTick(value, top) {
  if (value === 0) return "0";
  if (top >= 10000) return `${(value / 1000).toLocaleString("en-AU")}K`;
  return value.toLocaleString("en-AU");
}

function addChart(bubble, chart) {
  if (!chart || !chart.values.length) return;
  const figure = document.createElement("figure");
  figure.className = "chart";
  const caption = document.createElement("figcaption");
  caption.textContent = `${chart.title} (${chart.unit})`;
  figure.appendChild(caption);
  bubble.appendChild(figure);

  const width = Math.max(figure.clientWidth, 280);
  const height = 220;
  const left = 52;
  const right = 8;
  const top = 10;
  const bottom = 28;
  const plotW = width - left - right;
  const plotH = height - top - bottom;
  const max = Math.max(...chart.values.filter((v) => v !== null), 0);
  const step = niceStep(max || 1, 4);
  const yTop = Math.ceil((max || 1) / step) * step;
  const y = (v) => top + plotH - (v / yTop) * plotH;

  const root = svg("svg", {
    viewBox: `0 0 ${width} ${height}`,
    width: "100%",
    role: "img",
    "aria-label": caption.textContent,
  });
  figure.appendChild(root);

  for (let tick = 0; tick <= yTop + step / 2; tick += step) {
    svg("line", { x1: left, x2: width - right, y1: y(tick), y2: y(tick), class: "grid" }, root);
    const label = svg("text", { x: left - 6, y: y(tick) + 4, class: "tick", "text-anchor": "end" }, root);
    label.textContent = formatTick(tick, yTop);
  }

  const n = chart.values.length;
  const slot = plotW / n;
  const barW = Math.min(Math.max(slot - 2, 1), 40);
  const radius = Math.min(4, barW / 2);
  const longest = Math.max(...chart.labels.map((l) => l.length));
  const every = Math.max(1, Math.ceil((longest * 7 + 8) / slot));

  const tip = document.createElement("div");
  tip.className = "chart-tip";
  tip.hidden = true;
  figure.appendChild(tip);

  chart.values.forEach((value, i) => {
    const x = left + i * slot + (slot - barW) / 2;
    if (value !== null && value > 0) {
      const yv = y(value);
      const base = y(0);
      const r = Math.min(radius, base - yv);
      svg("path", {
        class: "bar",
        d: `M${x},${base} V${yv + r} Q${x},${yv} ${x + r},${yv} H${x + barW - r} ` +
          `Q${x + barW},${yv} ${x + barW},${yv + r} V${base} Z`,
      }, root);
    }
    if (i % every === 0) {
      const label = svg("text", {
        x: left + i * slot + slot / 2, y: height - 8, class: "tick", "text-anchor": "middle",
      }, root);
      label.textContent = chart.labels[i];
    }
    const hit = svg("rect", { x: left + i * slot, y: top, width: slot, height: plotH, class: "hit" }, root);
    svg("title", {}, hit).textContent = `${chart.labels[i]}: ${formatValue(value, chart.unit)}`;
    hit.addEventListener("mouseenter", () => {
      tip.textContent = `${chart.labels[i]}: ${formatValue(value, chart.unit)}`;
      tip.hidden = false;
      const px = ((left + i * slot + slot / 2) / width) * figure.clientWidth;
      tip.style.left = `${Math.min(Math.max(px, 60), figure.clientWidth - 60)}px`;
    });
    hit.addEventListener("mouseleave", () => {
      tip.hidden = true;
    });
  });
  svg("line", { x1: left, x2: width - right, y1: y(0), y2: y(0), class: "axis" }, root);

  const toggle = document.createElement("button");
  toggle.type = "button";
  toggle.className = "link";
  toggle.textContent = "Show as table";
  figure.appendChild(toggle);
  let table = null;
  toggle.addEventListener("click", () => {
    if (table) {
      table.remove();
      table = null;
      toggle.textContent = "Show as table";
      return;
    }
    table = document.createElement("table");
    const head = table.createTHead().insertRow();
    ["Period", chart.title].forEach((text) => {
      const th = document.createElement("th");
      th.textContent = text;
      head.appendChild(th);
    });
    const body = table.createTBody();
    chart.labels.forEach((label, i) => {
      const row = body.insertRow();
      row.insertCell().textContent = label;
      row.insertCell().textContent = formatValue(chart.values[i], chart.unit);
    });
    figure.appendChild(table);
    toggle.textContent = "Hide table";
  });
}

// ---------------------------------------------------------------- follow-up questions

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
    if (response.status === 401) {
      window.location.href = "/login";
      return;
    }
    if (!response.ok) {
      addMessage("bot error", data.detail || "Something went wrong. Please try again.", false);
      return;
    }
    sessionId = data.session_id;
    const bubble = addMessage("bot", data.answer_html, true);
    addChart(bubble, data.chart);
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
