"use strict";
// Todo lo que viene de QRadar o del modelo se inserta como texto, nunca como HTML: un log puede traer código.
const $ = (id) => document.getElementById(id);
const TOKEN = document.querySelector("meta[name=qradar-token]").content;

// El texto en inglés es la clave; es.js tiene el español.
let lang = "en";
try { if (localStorage.getItem("lang") === "es") lang = "es"; } catch { /* sin almacenamiento: inglés */ }
function t(text, values = {}) {
  const found = lang === "es" ? window.ES[text] ?? text : text;
  return found.trim().replace(/\{(\w+)\}/g, (_, key) => values[key]);
}

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key in node) node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((c) => c !== null && c !== undefined));
  return node;
}

async function api(path, body, signal) {
  let response;
  try {
    response = await fetch(`/api/${path}`, {
      method: body ? "POST" : "GET", signal,
      headers: { "X-QRadar-Token": TOKEN, "X-QRadar-Lang": lang, "Content-Type": "application/json" },
      body: body && JSON.stringify(body),
    });
  } catch (error) {
    if (error.name === "AbortError") throw error;
    throw new Error(t("The interface is not responding. Check that the program is still open in the terminal."));
  }
  if (path === "chat" && response.ok) return response;
  const data = await response.json().catch((error) => {
    if (error.name === "AbortError") throw error;
    return { error: `Error ${response.status}` };
  });
  if (!response.ok || data.error) throw new Error(data.error || `Error ${response.status}`);
  return data;
}
const tool = (name, args = {}) => api("tool", { name, arguments: args });

const number = (n) => (n === null || n === undefined ? "–" : Number(n).toLocaleString(lang, { useGrouping: "always" }));
function date(value) {
  const parsed = value ? new Date(value) : null;
  return parsed && !isNaN(parsed) ? parsed.toLocaleString(lang, { dateStyle: lang === "es" ? "short" : "medium", timeStyle: "short" }) : "–";
}
const level = (m) => (m >= 7 ? "high" : m >= 4 ? "mid" : "low");
const magnitude = (m) => el("span", { className: `mag ${level(m)}` }, String(m ?? "–"));
const STATUS = () => ({ OPEN: t("Open"), HIDDEN: t("Hidden"), CLOSED: t("Closed") });
const SOURCE_STATUS = () => ({ SUCCESS: [t("OK"), "low"], WARN: [t("Warning"), "mid"], WARNING: [t("Warning"), "mid"], ERROR: [t("Error"), "high"] });
function sourceStatus(item) {
  const raw = item.status && typeof item.status === "object" ? item.status.status : item.status;
  const [text, tone] = SOURCE_STATUS()[String(raw).toUpperCase()] || [t("No data"), "muted"];
  return el("span", { className: tone }, text);
}

// --- Vistas de datos ---------------------------------------------------------------------------

const input = (name, label, props = {}) => ({ name, label, node: el("input", { name, ...props }) });
const select = (name, label, options, value) => ({
  name, label, node: el("select", { name }, ...options.map(([v, t]) => el("option", { value: v, selected: v === value }, t))),
});

let offenseTypes = {};
const VIEWS = () => ({
  offenses: {
    page: 50, empty: t("No offenses match these filters."),
    filters: () => [
      select("status", t("Status"), [["OPEN", t("Open ")], ["CLOSED", t("Closed ")], ["HIDDEN", t("Hidden ")], ["ANY", t("All")]]),
      select("min_magnitude", t("Magnitude"), [["", t("Any")], ["4", t("4 or higher")], ["7", t("7 or higher")], ["9", t("9 or higher")]]),
      select("updated_last_hours", t("Updated "), [["", t("Any time")], ["24", t("Last 24 h")], ["168", t("Last 7 days")], ["720", t("Last 30 days")]]),
      input("text", t("Description contains")),
      select("sort", t("Sort by"), [["last_updated", t("Last updated")], ["newest", t("Newest")], ["oldest", t("Oldest")], ["magnitude", t("Highest magnitude")], ["event_count", t("Most events")], ["id", t("Number")]]),
    ],
    load: (f, page) => tool("list_offenses", { ...clean(f, ["min_magnitude", "updated_last_hours"]), ...page }),
    columns: [
      [t("Mag."), (o) => magnitude(o.magnitude)], [t("No."), (o) => String(o.id), "num"], [t("Description"), (o) => o.description || "–", "wide"],
      [t("Source"), (o) => o.offense_source || "–"], [t("Events"), (o) => number(o.event_count), "num"],
      [t("Status"), (o) => STATUS()[o.status] || o.status], [t("Updated"), (o) => date(o.last_updated_time), "nowrap"],
    ],
    detail: offenseDetail,
  },
  events: {
    empty: t("No logs match these filters in that period."),
    filters: () => [
      select("window", t("Period"), [["15m", t("Last 15 min")], ["1h", t("Last hour")], ["6h", t("Last 6 h")], ["24h", t("Last 24 h")], ["3d", t("Last 3 days")], ["7d", t("Last 7 days")]], "1h"),
      input("ip", t("Source or destination IP")), input("user", t("User contains")), input("name", t("Event contains")), input("source", t("Log source contains")),
      select("limit", t("Rows"), [["100", "100"], ["250", "250"], ["500", "500"]]),
    ],
    load: (f, page, signal) => api("events", { ...f, timeout: timeout() }, signal),
    columns: [
      [t("Time"), (e) => e.event_time || "–", "nowrap"], [t("Mag."), (e) => magnitude(e.magnitude)], [t("Event"), (e) => e.event_name || "–", "wide"],
      [t("Log source"), (e) => e.log_source || "–"], [t("Source"), (e) => e.sourceip || "–"], [t("Destination"), (e) => e.destinationip || "–"], [t("User"), (e) => e.username || "–"],
    ],
    detail: eventDetail,
  },
  sources: {
    page: 50, empty: t("No log sources match these filters."),
    filters: () => [
      input("name_contains", t("Name contains")),
      select("status", t("Status"), [["", t("Any")], ["ERROR", t("Error")], ["WARN", t("Warning")], ["SUCCESS", t("OK")], ["NA", t("No data")]]),
      select("silent_hours", t("No logs for"), [["", t("All")], ["1", t("1 h or more")], ["24", t("24 h or more")], ["168", t("7 days or more")]]),
      select("sort", t("Sort by"), [["name", t("Name")], ["oldest_event", t("Silent the longest")], ["id", t("Number")]]),
    ],
    load: (f, page) => tool("list_log_sources", { ...clean(f, ["silent_hours"]), ...page }),
    columns: [
      [t("Name"), (s) => s.name || "–", "wide"], [t("Status"), sourceStatus], [t("Enabled"), (s) => (s.enabled ? t("Yes") : "No")],
      [t("Last log"), (s) => (s.last_event_time ? date(s.last_event_time) : t("Never")), "nowrap"], [t("No."), (s) => String(s.id), "num"],
    ],
    detail: sourceDetail,
  },
  sets: {
    page: 50, empty: t("No reference sets match these filters."),
    filters: () => [
      input("name_contains", t("Name contains")),
      select("sort", t("Sort by"), [["name", t("Name")], ["elements", t("Most elements")]]),
    ],
    load: (f, page) => tool("list_reference_sets", { ...clean(f, []), ...page }),
    columns: [
      [t("Name"), (s) => s.name, "wide"], [t("Type"), (s) => s.element_type || "–"], [t("Elements"), (s) => number(s.number_of_elements), "num"],
      [t("Created"), (s) => date(s.creation_time), "nowrap"],
    ],
    detail: setDetail,
  },
});

function clean(filters, numeric) {
  const entries = Object.entries(filters).filter(([, v]) => v !== "");
  return Object.fromEntries(entries.map(([k, v]) => [k, numeric.includes(k) ? Number(v) : v]));
}

let view = "offenses", offset = 0, request = 0, customAql = null;

// `keep` conserva filtros, página y AQL al cambiar de idioma.
function openView(name, keep) {
  const aql = keep && customAql ? customAql.value : null;
  const values = keep ? Object.fromEntries(new FormData($("filters"))) : {};
  view = name; customAql = null;
  if (!keep) offset = 0;
  for (const tab of document.querySelectorAll("[role=tab]")) tab.setAttribute("aria-selected", String(tab.dataset.view === name));
  const fields = VIEWS()[name].filters();
  for (const { name: key, node } of fields) if (key in values) node.value = values[key];
  for (const { node } of fields) if (node.tagName === "SELECT") node.addEventListener("change", search);
  $("filters").replaceChildren(
    ...fields.map(({ label, node }) => el("label", {}, label, node)),
    el("button", { className: "primary" }, t("Search")),
  );
  if (name === "events") $("filters").append(el("button", { type: "button", id: "aql-toggle", onclick: toggleAql }, t("Edit AQL")));
  if (aql !== null) { toggleAql(); customAql.value = aql; }
  closeDetail();
  load();
}

function search() { offset = 0; closeDetail(); load(); }

function toggleAql() {
  if (customAql) return openView("events");
  customAql = el("textarea", { rows: 3, spellcheck: false, value: lastQuery, "aria-label": t("AQL query") });
  for (const label of $("filters").querySelectorAll("label")) label.hidden = true;
  $("filters").prepend(el("div", { className: "aql" }, customAql));
  $("aql-toggle").textContent = t("Back to filters");
}

let lastQuery = "";
let loading = null;
async function load() {
  // La búsqueda anterior ya no interesa: al abortarla se cancela también en QRadar.
  loading?.abort();
  loading = new AbortController();
  const current = VIEWS()[view], id = ++request, { signal } = loading, stop = loading;
  const filters = Object.fromEntries(new FormData($("filters")));
  $("list").replaceChildren(view === "events"
    ? el("div", { className: "message muted" }, el("p", {}, t("Searching for up to {time}…", { time: duration(timeout()) })), el("button", { type: "button", onclick: () => stop.abort() }, t("Stop")))
    : el("p", { className: "message muted" }, t("Querying QRadar…")));
  try {
    const data = customAql ? await api("events", { query: customAql.value, timeout: timeout() }, signal) : await current.load(filters, { limit: current.page, offset }, signal);
    if (id !== request) return;
    if (data.query) lastQuery = data.query;
    renderList(current, data);
  } catch (error) {
    if (id !== request) return;
    $("list").replaceChildren(el("div", { className: "message" }, 
      error.name === "AbortError" ? el("p", {}, t("Search stopped.")) : el("p", { className: "error" }, error.message),
      el("button", { type: "button", onclick: load }, t("Retry")),
      view === "events" ? el("button", { type: "button", onclick: openSettings }, t("Settings")) : null));
  }
}

function renderList(current, data) {
  const items = data.items || data.rows || [];
  // Con AQL propio las columnas dependen de la consulta.
  const columns = customAql && items.length ? Object.keys(items[0]).map((key) => [key, (row) => String(row[key] ?? "–")]) : current.columns;
  if (!items.length) return $("list").replaceChildren(el("p", { className: "message muted" }, current.empty));
  const body = items.map((item) => {
    const open = () => {
      document.querySelector("tr.selected")?.classList.remove("selected");
      row.classList.add("selected");
      current.detail(item);
    };
    const row = el("tr", { className: "click", tabIndex: 0, onclick: open, onkeydown: (e) => { if (e.key === "Enter") open(); } },
      ...columns.map(([, cell, kind]) => el("td", { className: kind || "" }, cell(item))));
    return row;
  });
  const table = el("table", {}, el("thead", {}, el("tr", {}, ...columns.map(([label, , kind]) => el("th", { className: kind === "num" ? "num" : "", scope: "col" }, label)))), el("tbody", {}, ...body));
  const foot = el("div", { className: "foot" });
  if (data.rows) {
    foot.append(data.truncated ? t("Showing {n} rows. There may be more: narrow the period or the filters.", { n: number(items.length) }) : t("{n} rows", { n: number(items.length) }));
  } else {
    const total = data.total ?? null, end = offset + items.length;
    foot.append(
      el("span", { className: "grow" }, t(total === null ? "{from} to {to}" : "{from} to {to} of {total}", { from: number(offset + 1), to: number(end), total: number(total) })),
      el("button", { type: "button", disabled: !offset, onclick: () => { offset = Math.max(0, offset - current.page); load(); } }, t("Previous")),
      el("button", { type: "button", disabled: data.next_offset === undefined, onclick: () => { offset = data.next_offset; load(); } }, t("Next")),
    );
  }
  $("list").replaceChildren(el("div", { className: "scroll" }, table), foot);
}

// --- Detalle -----------------------------------------------------------------------------------

let detailId = 0;
function closeDetail() { detailId++; $("detail").hidden = true; document.querySelector("tr.selected")?.classList.remove("selected"); }

function showDetail(title, fields, question, ...extra) {
  const rows = fields.filter(([, v]) => v !== null && v !== undefined && v !== "").flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v)]);
  $("detail").replaceChildren(
    el("div", { className: "title" }, el("h2", {}, title), el("button", { type: "button", onclick: closeDetail }, t("Close"))),
    el("dl", {}, ...rows),
    ...(question ? [el("button", { type: "button", onclick: () => prefill(question) }, t("Ask the chat"))] : []),
    ...extra,
  );
  $("detail").hidden = false;
  $("detail").scrollTop = 0;
  return ++detailId;
}

// Añade una sección que se carga después, si el detalle sigue abierto.
async function section(id, title, promise, render) {
  const box = el("div", {}, el("h3", {}, title), el("p", { className: "muted" }, t("Loading…")));
  $("detail").append(box);
  let content;
  try { content = render(await promise); } catch (error) { content = [el("p", { className: "error" }, error.message)]; }
  if (id === detailId) box.replaceChildren(el("h3", {}, title), ...content);
}

function offenseDetail(o) {
  const id = showDetail(t("Offense {id}", { id: o.id }), [
    [t("Description"), o.description], [t("Magnitude"), magnitude(o.magnitude)],
    [t("Severity"), String(o.severity ?? "–")], [t("Credibility"), String(o.credibility ?? "–")], [t("Relevance"), String(o.relevance ?? "–")],
    [t("Type"), offenseTypes[o.offense_type]], [t("Source"), o.offense_source], [t("Status"), STATUS()[o.status] || o.status],
    [t("Assigned to"), o.assigned_to || t("Nobody")], [t("Events"), number(o.event_count)], [t("Flows"), number(o.flow_count)],
    [t("Start"), date(o.start_time)], [t("Updated"), date(o.last_updated_time)], [t("Categories"), (o.categories || []).join(", ")],
  ], t("Triage offense {id}: what happened, which events AQL shows, and what you would do next.", { id: o.id }));
  section(id, t("Log sources"), tool("get_offense", { offense_id: o.id }), (d) =>
    (d.log_sources || []).length ? [el("p", {}, d.log_sources.map((s) => s.name).join(", "))] : [el("p", { className: "muted" }, t("No log sources."))]);
  section(id, t("Notes"), tool("list_offense_notes", { offense_id: o.id }), (d) =>
    d.items.length ? d.items.map((n) => el("p", {}, el("span", { className: "muted" }, `${n.username || "–"}, ${date(n.create_time)}: `), n.note_text || "")) : [el("p", { className: "muted" }, t("No notes."))]);
}

function eventDetail(e) {
  if (customAql) return showDetail(t("Row"), Object.entries(e).map(([k, v]) => [k, String(v ?? "–")]));
  showDetail(e.event_name || t("Log"), [
    [t("Time"), e.event_time], [t("Category"), e.category_name], [t("Log source"), e.log_source], [t("Source"), e.sourceip], [t("Destination"), e.destinationip],
    [t("User"), e.username], [t("Magnitude"), magnitude(e.magnitude)], [t("Count"), number(e.eventcount)],
  ], t("What other activity did IP {ip} have in the last 24 hours? Summarize the events by type.", { ip: e.sourceip }),
  el("h3", {}, t("Original log")), el("pre", {}, e.payload || t("No content.")));
}

function sourceDetail(s) {
  showDetail(s.name || t("Log source"), [
    [t("Status"), sourceStatus(s)], [t("Message"), (s.status?.messages || []).map((m) => m.text || m).filter((m) => typeof m === "string").join(" ")],
    [t("Enabled"), s.enabled ? t("Yes") : "No"], [t("Last log"), s.last_event_time ? date(s.last_event_time) : t("Never")],
    [t("Description"), s.description], [t("Created "), date(s.creation_date)], [t("Modified"), s.modified_date ? date(s.modified_date) : null], [t("Number"), String(s.id)],
  ], t("Check log source {id} ({name}): is it sending events normally?", { id: s.id, name: s.name }));
}

function setDetail(s) {
  const id = showDetail(s.name, [[t("Type"), s.element_type], [t("Elements"), number(s.number_of_elements)], [t("Created"), date(s.creation_time)]],
    t("What does the reference set \"{name}\" contain?", { name: s.name }));
  section(id, t("Contents"), tool("get_reference_set", { name: s.name, limit: 500 }), (d) => {
    if (!d.items.length) return [el("p", { className: "muted" }, t("It is empty."))];
    const rows = d.items.map((i) => el("tr", {}, el("td", {}, String(i.value)), el("td", {}, date(i.last_seen))));
    const filter = el("input", { type: "search", placeholder: t("Filter"), "aria-label": t("Filter elements"), oninput: () => {
      for (const row of rows) row.hidden = !row.firstChild.textContent.toLowerCase().includes(filter.value.toLowerCase());
    } });
    const partial = d.truncated ? el("p", { className: "muted" }, t("Showing {n} of {total}. The filter only searches these.", { n: number(d.items.length), total: number(d.total) })) : null;
    return [partial, filter, el("table", {}, el("thead", {}, el("tr", {}, el("th", {}, t("Value")), el("th", {}, t("Last seen")))), el("tbody", {}, ...rows))].filter(Boolean);
  });
}

// --- Chat --------------------------------------------------------------------------------------

const TOOL_NAMES = () => ({
  list_offenses: t("Searching offenses"), get_offense: t("Reading the offense"), list_closing_reasons: t("Reading the closing reasons"), list_users: t("Searching users"),
  add_offense_note: t("Adding a note"), close_offense: t("Closing the offense"), assign_offense: t("Assigning the offense"),
  list_offense_notes: t("Reading notes"), list_offense_types: t("Reading offense types"),
  run_aql: t("Searching logs"), get_ariel_fields: t("Looking up fields"), list_ariel_databases: t("Looking up databases"),
  list_log_sources: t("Searching log sources"), get_log_source: t("Reading the log source"), list_reference_sets: t("Searching reference sets"),
  get_reference_set: t("Reading the reference set"), qradar_connection_check: t("Testing the connection"), qradar_system_info: t("Reading the version"),
});
const SUGGESTIONS = () => [t("Which open offenses are the most serious?"), t("Which IP generated the most events in the last 24 hours?"), t("Which log sources have not sent logs for more than a day?")];
let state = null, running = null;

function inline(text) {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`)/).map((part) =>
    /^\*\*.+\*\*$/.test(part) ? el("strong", {}, part.slice(2, -2)) : /^`.+`$/.test(part) ? el("code", {}, part.slice(1, -1)) : part);
}

// Markdown básico, sin enlaces ni imágenes: una imagen podría sacar datos hacia otro sitio.
function markdown(text) {
  const out = [], lines = text.split("\n"), cells = (l) => l.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (line.trim().startsWith("```")) {
      const code = [];
      while (++i < lines.length && !lines[i].trim().startsWith("```")) code.push(lines[i]);
      out.push(el("pre", {}, code.join("\n")));
    } else if (line.includes("|") && /^[\s|:-]*-[\s|:-]*$/.test(lines[i + 1] || "") && lines[i + 1].includes("|")) {
      const head = el("tr", {}, ...cells(line).map((c) => el("th", {}, ...inline(c)))), rows = [];
      for (i += 2; i < lines.length && lines[i].includes("|"); i++) rows.push(el("tr", {}, ...cells(lines[i]).map((c) => el("td", {}, ...inline(c)))));
      i--;
      out.push(el("table", {}, el("thead", {}, head), el("tbody", {}, ...rows)));
    } else if (/^\s*([-*•]|\d+[.)])\s+/.test(line)) {
      const ordered = /^\s*\d/.test(line), pattern = ordered ? /^\s*(\d+)[.)]\s+/ : /^\s*[-*•]\s+/, items = [];
      const start = ordered ? Number(line.match(pattern)[1]) : 0;
      for (; i < lines.length && pattern.test(lines[i]); i++) items.push(el("li", {}, ...inline(lines[i].replace(pattern, ""))));
      i--;
      out.push(ordered ? el("ol", { start }, ...items) : el("ul", {}, ...items));
    } else if (/^#{1,6}\s/.test(line)) out.push(el("h3", {}, ...inline(line.replace(/^#+\s/, ""))));
    else if (line.trim() && !/^\s*-{3,}\s*$/.test(line)) out.push(el("p", {}, ...inline(line)));
  }
  return out;
}

function add(node) { $("log").append(node); $("log").scrollTop = $("log").scrollHeight; return node; }

function emptyChat() {
  $("log").replaceChildren(el("div", { className: "suggestions" }, ...SUGGESTIONS().map((s) => el("button", { type: "button", onclick: () => prefill(s) }, s))));
}

// Datos leídos de QRadar por el programa, no escritos por el modelo: es lo que se va a cambiar de verdad.
function confirmCard({ id, change }) {
  const o = change.offense, status = el("span", { className: "muted", role: "status" });
  const title = { note: t("Add a note to offense {id}?", { id: o.id }), close: t("Close offense {id}?", { id: o.id }), assign: t("Assign offense {id}?", { id: o.id }) }[change.action];
  const rows = [
    [t("Description"), o.description], [t("Source"), o.offense_source], [t("Magnitude"), magnitude(o.magnitude)], [t("Assigned to"), o.assigned_to || t("Nobody")],
    [t("Closing reason"), change.reason], [t("New assignee"), change.username], [t("Note"), change.note],
  ].filter(([, v]) => v).flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v)]);
  const answer = async (accept) => {
    for (const button of buttons) button.disabled = true;
    try { await api("confirm", { id, accept }); status.textContent = accept ? t("Confirmed.") : t("Rejected."); } catch (error) { status.textContent = error.message; }
  };
  const buttons = [el("button", { type: "button", className: "primary", onclick: () => answer(true) }, t("Apply in QRadar")), el("button", { type: "button", onclick: () => answer(false) }, t("Do not apply"))];
  return el("div", { className: "confirm", role: "group", "aria-label": title }, el("h3", {}, title), el("dl", {}, ...rows), el("div", { className: "row" }, ...buttons, status));
}

function prefill(text) { $("question").value = text; $("question").focus(); }

async function ask(event) {
  event.preventDefault();
  if (running) return running.abort();
  const question = $("question").value.trim();
  if (!question) return;
  if (!state?.llm) return openDialog();
  $("log").querySelector(".suggestions")?.remove();
  add(el("div", { className: "msg user" }, question));
  $("question").value = "";
  const box = add(el("div", { className: "msg" })), wait = el("div", { className: "step" }, t("Thinking…"));
  const put = (...nodes) => { wait.before(...nodes); $("log").scrollTop = $("log").scrollHeight; };
  box.append(wait);
  running = new AbortController();
  $("send").textContent = t("Stop"); $("new-chat").disabled = $("llm-button").disabled = true;
  let finished = false;
  const handle = (step) => {
    if (step.type === "tool") put(el("div", { className: "step" }, `${TOOL_NAMES()[step.name] || step.name}: `, el("code", {}, step.arguments.query || JSON.stringify(step.arguments))));
    else if (step.type === "tool_error") put(el("div", { className: "step error" }, step.text));
    else if (step.type === "confirm") { const card = confirmCard(step); put(card); card.scrollIntoView({ block: "start" }); }
    else if (step.type === "change") {
      put(el("p", { className: step.done ? "low" : "muted" }, step.text));
      if (step.done && view === "offenses") { closeDetail(); load(); }
    } else if (step.type === "answer") { finished = true; put(...markdown(step.text), el("div", { className: "summary" }, step.summary)); }
    else { finished = true; put(el("p", { className: "error" }, step.text)); $("question").value ||= question; }
  };
  try {
    const response = await api("chat", { question, timeout: timeout() }, running.signal);
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    for (let buffer = "", chunk; !(chunk = await reader.read()).done;) {
      const lines = (buffer + chunk.value).split("\n");
      buffer = lines.pop();
      lines.filter(Boolean).forEach((l) => handle(JSON.parse(l)));
    }
    if (!finished) throw new Error(t("The answer was interrupted."));
  } catch (error) {
    put(el("p", { className: "error" }, error.name === "AbortError" ? t("Stopped. This question is not kept in the conversation.") : error.message));
    $("question").value ||= question;
  } finally {
    wait.remove(); running = null;
    for (const button of box.querySelectorAll(".confirm button")) button.disabled = true;
    $("send").textContent = t("Send"); $("new-chat").disabled = $("llm-button").disabled = false;
  }
}

// --- Ajustes -----------------------------------------------------------------------------------

const TIMEOUTS = [30, 60, 120, 300, 600, 1200, 1800];
let savedTimeout = null;
try { savedTimeout = Number(localStorage.getItem("timeout")) || null; } catch { /* sin almacenamiento */ }
// undefined hasta conocer el valor de .env: entonces decide el servidor.
const timeout = () => (savedTimeout >= 10 && savedTimeout <= 1800 ? savedTimeout : state?.aql_timeout);
const duration = (s) => (s === undefined ? "…" : s === 60 ? t("1 minute") : s % 60 ? t("{n} seconds", { n: s }) : t("{n} minutes", { n: s / 60 }));

function openSettings() {
  const now = timeout();
  const values = [...new Set([...TIMEOUTS, now])].filter(Boolean).sort((a, b) => a - b);
  $("timeout").replaceChildren(...values.map((s) => el("option", { value: s, selected: s === now }, duration(s))));
  $("settings-dialog").showModal();
}

function saveSettings(event) {
  event.preventDefault();
  savedTimeout = Number($("timeout").value);
  try { localStorage.setItem("timeout", savedTimeout); } catch { /* solo dura hasta recargar */ }
  $("settings-dialog").close();
}

// --- Selector de modelo ------------------------------------------------------------------------

const chosen = () => state.providers.find((p) => p.id === $("providers").querySelector(":checked")?.value);

function showModel() {
  const llm = state.llm;
  $("demo").hidden = !state.demo;
  $("llm-name").textContent = llm ? llm.model : t("Choose model");
  $("llm-place").hidden = !llm;
  $("llm-place").textContent = llm?.cloud ? t("Cloud") : t("Local");
  $("llm-place").classList.toggle("cloud", Boolean(llm?.cloud));
  $("privacy").textContent = !llm ? "" : llm.cloud ? t("Your questions and the data the chat looks up are sent to {service}.", { service: t(llm.label) }) : t("Chat data goes only to your local model.");
}

function openDialog() {
  const selected = state.llm?.provider || "local";
  $("providers").replaceChildren(...state.providers.map((p) =>
    el("label", {}, el("input", { type: "radio", name: "provider", value: p.id, checked: p.id === selected, onchange: pickProvider }), t(p.label))));
  pickProvider();
  $("llm-dialog").showModal();
}

function pickProvider() {
  const p = chosen();
  $("url-row").hidden = !p.editable_url; $("llm-url").value = p.url;
  if (p.id === "custom") $("llm-url").setAttribute("list", "known-urls"); else $("llm-url").removeAttribute("list");
  $("llm-key").value = "";
  $("key-help").textContent = p.has_key ? t("A key is already saved. Leave this empty to use it.")
    : (p.needs_key ? "" : t("Optional.") + " ") + t("Kept in memory until you close the program. To avoid typing it each time, put it in .env as {name}.", { name: p.key_env });
  $("llm-model").replaceChildren();
  $("consent-row").hidden = !p.cloud; $("consent").checked = false;
  $("consent-text").textContent = t("I understand that my questions and the QRadar data the chat looks up (IPs, users, logs) will be sent to {service}, and that API usage is billed separately.", { service: p.id === "custom" ? t("this service") : p.label });
  $("llm-error").textContent = "";
  modelsRequest++;
  if (p.id === "local" || p.has_key) loadModels();
}

const llmForm = () => ({ provider: chosen().id, url: $("llm-url").value, key: $("llm-key").value, model: $("llm-model").value });

let modelsRequest = 0;
async function loadModels() {
  const { id } = chosen(), mine = ++modelsRequest;
  $("llm-error").textContent = "";
  $("llm-model").replaceChildren(el("option", { value: "" }, t("Searching…")));
  try {
    const { models } = await api("models", llmForm());
    if (mine !== modelsRequest) return;
    const wanted = state.llm?.provider === id ? state.llm.model : id === "local" ? state.local_model : "";
    $("llm-model").replaceChildren(...models.map((m) => el("option", { value: m, selected: m === wanted }, m)));
    if (!models.length) $("llm-error").textContent = t("That service has no models available.");
  } catch (error) {
    if (mine !== modelsRequest) return;
    $("llm-model").replaceChildren();
    $("llm-error").textContent = error.message;
  }
}

async function saveModel(event) {
  event.preventDefault();
  if (!$("llm-model").value) return loadModels(); // p. ej. al pulsar Intro tras escribir la clave
  $("llm-save").disabled = true;
  try {
    state = await api("llm", { ...llmForm(), accept_cloud: $("consent").checked });
    $("llm-key").value = "";
    $("llm-dialog").close();
    showModel(); emptyChat(); $("question").focus();
  } catch (error) { $("llm-error").textContent = error.message; } finally { $("llm-save").disabled = false; }
}

// --- Idioma ------------------------------------------------------------------------------------

// Textos fijos de index.html: data-t traduce el contenido y data-t-attr los atributos que nombra.
function translatePage() {
  document.documentElement.lang = $("lang").value = lang;
  for (const node of document.querySelectorAll("[data-t]")) node.textContent = t(node.dataset.t ||= node.textContent);
  for (const node of document.querySelectorAll("[data-t-attr]")) {
    for (const name of node.dataset.tAttr.split(" ")) {
      const key = `original-${name}`;
      if (!node.hasAttribute(key)) node.setAttribute(key, node.getAttribute(name));
      node.setAttribute(name, t(node.getAttribute(key)));
    }
  }
}

function setLang(value) {
  lang = value;
  try { localStorage.setItem("lang", lang); } catch { /* solo dura hasta recargar */ }
  translatePage();
  showConnection();
  if (state) showModel();
  $("send").textContent = running ? t("Stop") : t("Send");
  if ($("log").querySelector(".suggestions")) emptyChat();
  openView(view, true);
}

let connection = () => t("Connecting…"), connectionError = false;
function showConnection() { $("connection").textContent = connection(); $("connection").className = connectionError ? "error" : "muted"; }

// --- Inicio ------------------------------------------------------------------------------------

function resizeChat(height) {
  document.documentElement.style.setProperty("--chat-h", `${Math.min(Math.max(height, 180), innerHeight - 180)}px`);
}
$("splitter").addEventListener("pointerdown", (e) => {
  $("splitter").setPointerCapture(e.pointerId);
  const move = (m) => resizeChat(innerHeight - m.clientY);
  $("splitter").addEventListener("pointermove", move);
  $("splitter").addEventListener("lostpointercapture", () => $("splitter").removeEventListener("pointermove", move), { once: true });
});
$("splitter").addEventListener("keydown", (e) => {
  const step = { ArrowUp: 40, ArrowDown: -40 }[e.key];
  if (step) { e.preventDefault(); resizeChat($("chat").offsetHeight + step); }
});
document.querySelector("nav").addEventListener("click", (e) => { if (e.target.dataset.view) openView(e.target.dataset.view); });
$("filters").addEventListener("submit", (e) => { e.preventDefault(); search(); });
$("ask").addEventListener("submit", ask);
$("question").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (!running) $("ask").requestSubmit(); } });
$("new-chat").addEventListener("click", async () => { try { await api("reset", {}); emptyChat(); } catch (error) { add(el("p", { className: "error" }, error.message)); } });
$("llm-button").addEventListener("click", () => state && openDialog());
$("llm-cancel").addEventListener("click", () => $("llm-dialog").close());
$("settings-button").addEventListener("click", openSettings);
$("settings-cancel").addEventListener("click", () => $("settings-dialog").close());
$("settings-form").addEventListener("submit", saveSettings);
$("load-models").addEventListener("click", loadModels);
$("llm-form").addEventListener("submit", saveModel);

$("lang").addEventListener("change", (e) => setLang(e.target.value));

(async () => {
  translatePage();
  emptyChat();
  openView("offenses");
  try { state = await api("status"); showModel(); } catch (error) { connection = () => error.message; connectionError = true; return showConnection(); }
  try {
    const host = new URL((await tool("qradar_connection_check")).url).hostname;
    connection = () => t("Connected to {host}", { host });
  } catch { connection = () => t("Not connected to QRadar"); connectionError = true; }
  showConnection();
  try { offenseTypes = Object.fromEntries((await tool("list_offense_types")).items.map((o) => [o.id, o.name])); } catch { /* el detalle omite el tipo */ }
})();
