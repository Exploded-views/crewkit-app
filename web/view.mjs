// Pure view logic (no DOM, no network). P1.4 red-phase stubs: each throws until implemented.
// Types are JSDoc only; there is no build step.

/**
 * @typedef {{id: string, client: string, kind: string, title: string, ageText: string,
 *            due: string|null, overdue: boolean}} NeedRow
 * @typedef {{collectedAt: string|null, stale: "none"|"amber"|"red", needs: NeedRow[],
 *            total: number, chips: {client: string, open: number}[],
 *            blocked: {client: string, items: number}[], landed: unknown[], empty: boolean}} ViewModel
 */

/**
 * Build the screen model from a home body, a meta body and the current time.
 * @param {object} home crewkit.owner.home/v1 body
 * @param {object} meta crewkit.owner.meta/v1 body
 * @param {Date} now
 * @returns {ViewModel}
 */
export function viewModel(home, meta, now) {
  throw new Error("not implemented");
}

/**
 * Human age text for a duration in milliseconds.
 * @param {number} ms
 * @returns {string}
 */
export function ageText(ms) {
  throw new Error("not implemented");
}

/**
 * Accept only schema major v1 ("crewkit.owner.<name>/v1").
 * @param {unknown} schema
 * @returns {"ok"|"refuse"}
 */
export function checkMajor(schema) {
  throw new Error("not implemented");
}

/**
 * The enrolment code from location.hash ("#<code>") only; never from location.search.
 * @param {{hash?: string, search?: string}} location
 * @returns {string|null}
 */
export function enrolCode(location) {
  throw new Error("not implemented");
}
