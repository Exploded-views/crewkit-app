// Pure view logic (no DOM, no network). Types are JSDoc only; there is no build step.

/**
 * @typedef {{id: string, client: string, kind: string, title: string, ageText: string,
 *            due: string|null, overdue: boolean}} NeedRow
 * @typedef {{collectedAt: string|null, stale: "none"|"amber"|"red", needs: NeedRow[],
 *            total: number, chips: {client: string, open: number}[],
 *            blocked: {client: string, items: number}[], landed: unknown[], empty: boolean}} ViewModel
 */

const MINUTE = 60 * 1000;
const AMBER_AFTER_MINUTES = 90;
const RED_AFTER_MINUTES = 180;
const SCHEMA = /^crewkit\.owner\.[a-z-]+\/v1$/;
const CODE = /^[A-Za-z0-9_-]{43,128}$/;

function compare(a, b) {
  return a < b ? -1 : a > b ? 1 : 0;
}

function byClient(a, b) {
  return compare(a.client, b.client);
}

/** The newest parseable collected_at among the meta sources, or null. */
function newestCollected(meta) {
  const stamps = meta.sources
    .map((source) => source.collected_at)
    .filter((at) => typeof at === "string" && !Number.isNaN(Date.parse(at)));
  return stamps.reduce((a, b) => (Date.parse(b) > Date.parse(a) ? b : a), stamps[0] ?? null);
}

function staleness(collectedAt, now) {
  if (collectedAt === null) return "red";
  const minutes = (now.getTime() - Date.parse(collectedAt)) / MINUTE;
  if (minutes > RED_AFTER_MINUTES) return "red";
  return minutes > AMBER_AFTER_MINUTES ? "amber" : "none";
}

function needRow(row, now) {
  const due = row.due ?? null;
  return {
    id: row.id,
    client: row.client,
    kind: row.kind,
    title: row.title ?? "(no title)",
    ageText: ageText(now.getTime() - Date.parse(row.waiting_since)),
    due: due,
    overdue: due !== null && Date.parse(due) < now.getTime(),
  };
}

/**
 * Build the screen model from a home body, a meta body and the current time.
 * @param {object} home crewkit.owner.home/v1 body
 * @param {object} meta crewkit.owner.meta/v1 body
 * @param {Date} now
 * @returns {ViewModel}
 */
export function viewModel(home, meta, now) {
  const collectedAt = newestCollected(meta);
  const needs = home.needs
    .slice()
    .sort((a, b) => compare(a.waiting_since, b.waiting_since) || compare(a.id, b.id))
    .map((row) => needRow(row, now));
  return {
    collectedAt: collectedAt,
    stale: staleness(collectedAt, now),
    needs: needs,
    total: needs.length,
    chips: home.counts.map((c) => ({ client: c.client, open: c.open })).sort(byClient),
    blocked: home.blocked.map((b) => ({ client: b.client, items: b.items })).sort(byClient),
    landed: home.landed_today.slice(),
    empty: needs.length === 0,
  };
}

/**
 * Human age text for a duration in milliseconds.
 * @param {number} ms
 * @returns {string}
 */
export function ageText(ms) {
  if (typeof ms !== "number" || !Number.isFinite(ms)) return "unknown";
  const minutes = Math.floor(Math.max(ms, 0) / MINUTE);
  if (minutes < 1) return "just now";
  if (minutes < 60) return minutes + " min";
  const hours = Math.floor(minutes / 60);
  return hours < 24 ? hours + " h" : Math.floor(hours / 24) + " d";
}

/**
 * Accept only schema major v1 ("crewkit.owner.<name>/v1").
 * @param {unknown} schema
 * @returns {"ok"|"refuse"}
 */
export function checkMajor(schema) {
  return typeof schema === "string" && SCHEMA.test(schema) ? "ok" : "refuse";
}

/**
 * True when the URL hash should be cleared: any non-empty string, valid code or not.
 * @param {unknown} hash
 * @returns {boolean}
 */
export function shouldClearHash(hash) {
  return typeof hash === "string" && hash.length > 0;
}

/**
 * The enrolment code from location.hash ("#<code>") only; never from location.search.
 * @param {{hash?: string, search?: string}} location
 * @returns {string|null}
 */
export function enrolCode(location) {
  const hash = location.hash ?? "";
  const code = hash.startsWith("#") ? hash.slice(1) : "";
  return CODE.test(code) ? code : null;
}
