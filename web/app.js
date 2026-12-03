// Browser entry. DOM only through createElement and textContent; the logic is in view.mjs.
import { viewModel, ageText, checkMajor, enrolCode, shouldClearHash } from "/view.mjs";

const META = "/api/v1/meta";
const HOME = "/api/v1/home";
const ENROL = "/api/v1/enrol";
const POLL_MS = 10 * 60 * 1000;
const SIGNED_OUT = new Error("signed out");

const root = document.getElementById("app");
const remembered = new Map(); // url -> {etag, body}, for If-None-Match
let last = null; // {home, meta, at}: the newest good copy

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className !== undefined) node.className = className;
  return node;
}

function conditional(url) {
  const headers = {};
  if (remembered.has(url)) headers["If-None-Match"] = remembered.get(url).etag;
  return { credentials: "same-origin", headers: headers };
}

async function read(url, response) {
  if (response.status === 401) throw SIGNED_OUT;
  if (response.status === 304) return remembered.get(url).body;
  if (!response.ok) throw new Error("status " + response.status);
  const body = await response.json();
  remembered.set(url, { etag: response.headers.get("ETag"), body: body });
  return body;
}

async function load() {
  const [meta, home] = await Promise.all([
    fetch(META, conditional(META)).then((response) => read(META, response)),
    fetch(HOME, conditional(HOME)).then((response) => read(HOME, response)),
  ]);
  return { meta: meta, home: home };
}

function refreshButton() {
  const button = el("button", "Refresh");
  button.type = "button";
  button.addEventListener("click", refresh);
  return button;
}

function show(...nodes) {
  root.replaceChildren(...nodes);
}

function needsList(model) {
  if (model.empty) return el("p", "Nothing needs you");
  const list = el("ul");
  for (const row of model.needs) {
    const item = el("li");
    item.append(el("div", row.title));
    item.append(el("div", [row.client, row.kind, row.ageText].join(" / "), "muted"));
    if (row.due !== null) item.append(el("div", "due " + row.due, row.overdue ? "overdue" : "muted"));
    list.append(item);
  }
  return list;
}

function chips(model) {
  const box = el("div", undefined, "chips");
  for (const chip of model.chips) box.append(el("span", chip.client + ": " + chip.open + " open", "chip"));
  return box;
}

function blocked(model) {
  const list = el("ul");
  for (const row of model.blocked) list.append(el("li", row.client + ": " + row.items + " blocked"));
  return list;
}

function render(cachedNote) {
  const now = new Date();
  const model = viewModel(last.home, last.meta, now);
  const collected = model.collectedAt === null
    ? "No data collected yet"
    : "Collected " + ageText(now.getTime() - Date.parse(model.collectedAt)) + " ago";
  const nodes = [el("h1", "Needs you"), el("p", collected, "muted stale-" + model.stale)];
  if (cachedNote !== null) nodes.push(el("p", cachedNote, "stale-red"));
  nodes.push(refreshButton(), needsList(model), el("h2", "Open items"), chips(model));
  if (model.blocked.length > 0) nodes.push(el("h2", "Blocked"), blocked(model));
  show(...nodes);
}

function fail(error) {
  if (error === SIGNED_OUT) {
    show(el("p", "Not signed in. Open your enrolment link."), refreshButton());
  } else if (last === null) {
    show(el("p", "Cannot reach the server."), refreshButton());
  } else {
    render("Server unreachable; cached, " + ageText(Date.now() - last.at) + " old");
  }
}

async function refresh() {
  let fresh;
  try {
    fresh = await load();
  } catch (error) {
    fail(error);
    return;
  }
  if (checkMajor(fresh.home.schema) === "refuse" || checkMajor(fresh.meta.schema) === "refuse") {
    show(el("p", "This server uses a data version this app does not understand."), refreshButton());
    return;
  }
  last = { home: fresh.home, meta: fresh.meta, at: Date.now() };
  render(null);
}

async function enrol(code) {
  try {
    const response = await fetch(ENROL, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code: code }),
    });
    return response.status === 204;
  } catch {
    return false;
  }
}

async function start() {
  const code = enrolCode(location);
  // The code leaves the address bar before the request is sent.
  if (shouldClearHash(location.hash)) history.replaceState(null, "", "/");
  let enrolled = true;
  if (code !== null) enrolled = await enrol(code);
  if (!enrolled) {
    show(el("p", "Enrolment failed. Ask for a new link."));
    return;
  }
  await refresh();
  const visible = () => document.visibilityState === "visible";
  document.addEventListener("visibilitychange", () => { if (visible()) refresh(); });
  setInterval(() => { if (visible()) refresh(); }, POLL_MS);
}

start();
