import test from "node:test";
import assert from "node:assert/strict";

import { viewModel, ageText, checkMajor, enrolCode, shouldClearHash } from "../view.mjs";

const NOW = new Date("2026-12-02T12:00:00Z");
const MIN = 60 * 1000;

function iso(minutesAgo) {
  return new Date(NOW.getTime() - minutesAgo * MIN).toISOString().replace(".000Z", "Z");
}

function item(id, client, over) {
  return Object.assign({
    id: id, client: client, project: client + "/general", kind: "owner_ask", class: null,
    title: "title " + id, url: null, sources: [id], needs_owner: true,
    opened_at: iso(600), waiting_since: iso(600), due: null, state: "open",
    closed_at: null, closed_by: null, closed_by_source: null,
  }, over || {});
}

function home(needs, extra) {
  return Object.assign({
    schema: "crewkit.owner.home/v1", generated_at: iso(0), needs: needs || [],
    counts: [], blocked: [], landed_today: [],
  }, extra || {});
}

function meta(collectedAts) {
  return {
    schema: "crewkit.owner.meta/v1", generated_at: iso(0), version: "0.0.0",
    accepted_majors: ["v1"], clients: ["ev"],
    sources: collectedAts.map(function (at, i) {
      return { source: "ev/s" + i, collected_at: at, stale: false };
    }),
  };
}

function deepFreeze(value) {
  if (value && typeof value === "object" && !Object.isFrozen(value)) {
    Object.freeze(value);
    Object.values(value).forEach(deepFreeze);
  }
  return value;
}

function staleAt(minutesAgo) {
  return viewModel(home([]), meta([iso(minutesAgo)]), NOW).stale;
}

test("viewModel: needs are oldest waiting first, ties broken by id, whatever the input order", () => {
  const rows = [
    item("ob:c", "ev", { waiting_since: iso(30) }),
    item("ob:b", "ev", { waiting_since: iso(300) }),
    item("ob:a", "ev", { waiting_since: iso(300) }),
    item("ob:d", "ev", { waiting_since: iso(90) }),
  ];
  const model = viewModel(home(rows), meta([iso(1)]), NOW);
  assert.deepEqual(model.needs.map((r) => r.id), ["ob:a", "ob:b", "ob:d", "ob:c"]);
  const reversed = viewModel(home(rows.slice().reverse()), meta([iso(1)]), NOW);
  assert.deepEqual(reversed.needs.map((r) => r.id), ["ob:a", "ob:b", "ob:d", "ob:c"]);
});

test("viewModel: a need row is exactly id, client, kind, title, ageText, due, overdue", () => {
  const row = item("ob:a", "ev", {
    kind: "gate", waiting_since: iso(125), due: "2026-12-03T12:00:00Z",
    url: "https://example.invalid/x",
  });
  const model = viewModel(home([row]), meta([iso(1)]), NOW);
  assert.deepEqual(model.needs, [{
    id: "ob:a", client: "ev", kind: "gate", title: "title ob:a", ageText: "2 h",
    due: "2026-12-03T12:00:00Z", overdue: false,
  }]);
  assert.equal(model.total, 1);
});

test("viewModel: a null title shows (no title)", () => {
  const model = viewModel(home([item("ob:a", "unattributed", { title: null })]), meta([iso(1)]), NOW);
  assert.equal(model.needs[0].title, "(no title)");
});

test("viewModel: overdue only when due is strictly before now", () => {
  const rows = [
    item("ob:1", "ev", { due: iso(1) }),
    item("ob:2", "ev", { due: iso(0) }),
    item("ob:3", "ev", { due: iso(-60) }),
    item("ob:4", "ev", { due: null }),
  ];
  const byId = {};
  viewModel(home(rows), meta([iso(1)]), NOW).needs.forEach((r) => { byId[r.id] = r; });
  assert.equal(byId["ob:1"].overdue, true);
  assert.equal(byId["ob:2"].overdue, false);
  assert.equal(byId["ob:3"].overdue, false);
  assert.equal(byId["ob:4"].overdue, false);
  assert.equal(byId["ob:4"].due, null);
});

test("viewModel: stale thresholds are none up to 90 min, amber up to 3 h, then red", () => {
  assert.equal(staleAt(89), "none");
  assert.equal(staleAt(90), "none");
  assert.equal(staleAt(91), "amber");
  assert.equal(staleAt(179), "amber");
  assert.equal(staleAt(180), "amber");
  assert.equal(staleAt(181), "red");
  assert.equal(staleAt(0), "none");
});

test("viewModel: staleness uses the newest source and collectedAt reports it", () => {
  const newest = iso(10);
  const model = viewModel(home([]), meta([iso(500), newest, iso(200)]), NOW);
  assert.equal(model.collectedAt, newest);
  assert.equal(model.stale, "none");
});

test("viewModel: a null or missing collected_at is red, null sources ignored when another exists", () => {
  const none = viewModel(home([]), meta([null]), NOW);
  assert.equal(none.stale, "red");
  assert.equal(none.collectedAt, null);
  const empty = viewModel(home([]), meta([]), NOW);
  assert.equal(empty.stale, "red");
  assert.equal(empty.collectedAt, null);
  const mixed = viewModel(home([]), meta([null, iso(5)]), NOW);
  assert.equal(mixed.stale, "none");
  assert.equal(mixed.collectedAt, iso(5));
});

test("viewModel: empty is true only when nothing needs the owner", () => {
  const nothing = viewModel(home([], { counts: [{ client: "ev", open: 4 }] }), meta([iso(1)]), NOW);
  assert.equal(nothing.empty, true);
  assert.deepEqual(nothing.needs, []);
  assert.equal(nothing.total, 0);
  const some = viewModel(home([item("ob:a", "ev")]), meta([iso(1)]), NOW);
  assert.equal(some.empty, false);
});

test("viewModel: chips are one per client from counts, sorted by client, zero kept", () => {
  const counts = [{ client: "ev", open: 3 }, { client: "client-b", open: 0 }, { client: "client-a", open: 2 }];
  const model = viewModel(home([], { counts: counts }), meta([iso(1)]), NOW);
  assert.deepEqual(model.chips, [
    { client: "client-a", open: 2 }, { client: "client-b", open: 0 }, { client: "ev", open: 3 },
  ]);
});

test("viewModel: blocked rows and the landed list pass through", () => {
  const blocked = [{ client: "ev", items: 1 }, { client: "client-a", items: 2 }];
  const landed = [];
  const model = viewModel(home([], { blocked: blocked, landed_today: landed }), meta([iso(1)]), NOW);
  assert.deepEqual(model.blocked, [{ client: "client-a", items: 2 }, { client: "ev", items: 1 }]);
  assert.deepEqual(model.landed, []);
});

test("viewModel: does not change its input", () => {
  const h = deepFreeze(home([item("ob:b", "ev", { waiting_since: iso(10) }), item("ob:a", "ev")], {
    counts: [{ client: "ev", open: 2 }, { client: "client-a", open: 1 }],
    blocked: [{ client: "ev", items: 1 }, { client: "client-a", items: 1 }],
  }));
  const m = deepFreeze(meta([iso(5)]));
  const model = viewModel(h, m, NOW);
  assert.equal(model.needs.length, 2);
});

test("ageText: just now under a minute, then minutes, hours, days (floored)", () => {
  const table = [
    [0, "just now"], [59999, "just now"], [60000, "1 min"], [5 * MIN, "5 min"],
    [59 * MIN + 59999, "59 min"], [60 * MIN, "1 h"], [125 * MIN, "2 h"],
    [24 * 60 * MIN - 1, "23 h"], [24 * 60 * MIN, "1 d"], [48 * 60 * MIN, "2 d"],
    [100 * 24 * 60 * MIN, "100 d"],
  ];
  table.forEach(function (pair) {
    assert.equal(ageText(pair[0]), pair[1], "ms=" + pair[0]);
  });
});

test("ageText: a negative age (clock skew) is just now, a non-number is unknown", () => {
  assert.equal(ageText(-5000), "just now");
  assert.equal(ageText(NaN), "unknown");
  assert.equal(ageText(Infinity), "unknown");
  assert.equal(ageText(undefined), "unknown");
});

test("checkMajor: v1 is ok for the three owner schemas", () => {
  ["crewkit.owner.home/v1", "crewkit.owner.meta/v1", "crewkit.owner.needs/v1"].forEach(function (s) {
    assert.equal(checkMajor(s), "ok", s);
  });
});

test("checkMajor: any other major or a malformed value is refused", () => {
  ["crewkit.owner.home/v2", "crewkit.owner.home/v0", "crewkit.owner.home/v10",
   "crewkit.owner.home/v1x", "crewkit.owner.home/V1", "crewkit.owner.home", "crewkit.owner.home/",
   "", "v1", null, undefined, 1, {}, ["crewkit.owner.home/v1"]].forEach(function (s) {
    assert.equal(checkMajor(s), "refuse", String(s));
  });
});

const CODE43 = "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8S9t0_-x";
const CODE128 = "z".repeat(64) + "Y".repeat(32) + "0".repeat(16) + "_".repeat(8) + "-".repeat(8);

test("enrolCode: reads the code from the hash", () => {
  assert.equal(CODE43.length, 43);
  assert.equal(CODE128.length, 128);
  assert.equal(enrolCode({ hash: "#" + CODE43, search: "" }), CODE43);
  assert.equal(enrolCode({ hash: "#" + CODE128 }), CODE128);
});

test("enrolCode: never reads the query string", () => {
  assert.equal(enrolCode({ hash: "", search: "?" + CODE43 }), null);
  assert.equal(enrolCode({ hash: "", search: "?code=" + CODE43 }), null);
  assert.equal(enrolCode({ search: "?" + CODE43 }), null);
});

test("enrolCode: the hash wins over the query string", () => {
  const other = "B".repeat(43);
  assert.equal(enrolCode({ hash: "#" + CODE43, search: "?" + other }), CODE43);
});

test("enrolCode: a missing, empty or wrongly sized code is null", () => {
  assert.equal(enrolCode({}), null);
  assert.equal(enrolCode({ hash: "" }), null);
  assert.equal(enrolCode({ hash: "#" }), null);
  assert.equal(enrolCode({ hash: "#" + CODE43.slice(0, 42) }), null);
  assert.equal(enrolCode({ hash: "#" + CODE128 + "a" }), null);
});

test("enrolCode: characters outside A-Z a-z 0-9 _ - make it null", () => {
  ["+", "/", "=", " ", "%41", "&x=1", ".", "!"].forEach(function (bad) {
    assert.equal(enrolCode({ hash: "#" + CODE43.slice(0, 40) + bad + "ab" }), null, bad);
    assert.equal(enrolCode({ hash: "#" + CODE43 + bad }), null, bad);
  });
});

test("shouldClearHash: true for any non-empty hash, valid or malformed", () => {
  ["#" + CODE43, "#" + CODE128, "#" + CODE43.slice(0, 42), "#" + CODE128 + "a", "#", "#x", "#a+b",
   "#" + CODE43 + "%41", "#/route", "#&x=1", "#" + " ".repeat(3)].forEach(function (hash) {
    assert.equal(shouldClearHash(hash), true, hash);
  });
});

test("shouldClearHash: false for an empty hash and for a non-string", () => {
  assert.equal(shouldClearHash(""), false);
  [undefined, null, 0, {}, []].forEach(function (value) {
    assert.equal(shouldClearHash(value), false, String(value));
  });
});

test("shouldClearHash: agrees with enrolCode for a valid hash and covers what enrolCode refuses", () => {
  const good = "#" + CODE43;
  const bad = "#" + CODE43 + "+";
  assert.notEqual(enrolCode({ hash: good }), null);
  assert.equal(shouldClearHash(good), true);
  assert.equal(enrolCode({ hash: bad }), null);
  assert.equal(shouldClearHash(bad), true);
});
