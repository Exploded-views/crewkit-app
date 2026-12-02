# crewkit-app API v1 (Phase 1)

This document is the contract for the first phase of the owner status API. It names only codenames (`ev`, `client-a`, `client-b`); it contains no hosts, session names or people. Routes, field sets and rules below are pinned by the JSON Schemas in `schemas/v1/` and by the tests in `tests/`.

## Principles

- **Additive only.** Within v1 a release may add routes, optional query parameters and new schema files. It may not remove or rename a field, change a type, or widen an enum in a way that breaks a reader. A change that does so is a new major.
- **Unknown major refused.** Every body carries `schema`, written `crewkit.owner.<name>/v1`. A reader or the ingest route accepts exactly that form. Any other major (for example `crewkit.owner.feed/v2`) is refused, not guessed at.
- **Field sets are closed.** Every schema sets `additionalProperties` to false. An extra field is a violation, on the way in and on the way out.
- **Timestamps** are RFC 3339 UTC with seconds (`2026-12-02T12:00:00Z`). Ids are stable strings.
- **No body echo.** Error bodies are `application/problem+json` and never repeat any part of the input.

## Routes (Phase 1 only)

| Method | Path | Returns |
|---|---|---|
| GET | `/meta` | version, accepted majors, the caller's granted clients, source freshness (schema `meta`) |
| GET | `/home` | the first screen in one call: needs, counts, blocked counts, landed today (schema `home`) |
| GET | `/needs-owner` | items waiting on the owner, oldest first, granted clients only (items, schema `item`) |
| GET | `/health` | a tiny liveness answer with no client data |
| POST | `/ingest` | a collector feed (schema `feed`); 204 on success, 409 on a stale `seq`, 422 on a wall breach or an unknown major |

Later phases add routes additively. Phase 1 `/home` carries needs, blocked counts and landed today only.

## Schemas

All four live in `schemas/v1/` (JSON Schema draft 2020-12, `$id` equal to `crewkit.owner.<name>/v1`).

- **item**: `id`, `client`, `project`, `kind`, `class`, `title`, `url`, `sources`, `needs_owner`, `opened_at`, `waiting_since`, `due`, `state`, `closed_at`, `closed_by`, `closed_by_source`.
- **home**: `schema`, `generated_at`, `needs`, `counts`, `blocked`, `landed_today`.
- **meta**: `schema`, `generated_at`, `version`, `accepted_majors`, `clients`, `sources`.
- **feed**: `schema`, `generated_at`, `source`, `seq`, `collected_at`, `items`, `counts`.

### Item

- `id` is `gh:<org>/<repo>#<n>` when GitHub has the item, otherwise `ob:<outbox-id>`.
- `kind` is one of `owner_ask`, `gate`, `land_ask`, `review`, `decision`, `blocked`, `info`. `class` is `D`, `G`, `G+` or null.
- `state` is `open` or `closed`. `closed_by` is `owner`, `default`, `revoke`, `merged`, `superseded`, `done` or null.
- `closed_by_source` is `outbox` or `github` or null. A close by `owner` that was read from an outbox is labelled `closed_by_source: outbox` for display; it is never treated as proof for any landing gate, because any agent can write such a line.
- `waiting_since` is the earlier of the item's first-seen time and its due time minus 15 minutes.

## Containment

Each client has a containment ceiling for what leaves the server:

- **open** (`ev`): full items, with title and url.
- **titles**: items with title, url null.
- **counts** (walled clients such as `client-a`, `client-b`): no per-item row at all. Only a count per client is returned, in `counts`. No title, url, id or text from those items appears anywhere.
- An item that cannot be attributed to a client always has `title` null.

Attribution reads only the line's own `scope`, `to`, `by` and `via` tokens, plus the name of the outbox owner that wrote the line, against a private lane map. The outbox owner is always a token, whatever `by` and `via` say. A walled lane named in any of them wins over `ev`. A file path or a body text is never an input.

## Reading outbox lines

The collector reads each outbox line with a strict parser; a line that does not fit is ignored whole, never partly read.

- A header key may appear once. A repeated key (any key, even with the same value) makes the line invalid, so text after a first `scope` can never be reached through a second one.
- A full line carries `to`, `scope`, `needs`, `due` and `by`. A short line (`ack`, `intent`, `done`, `blocked`, `nack`) carries at least `by`. An inverted line (`<kind> <id>@<rev>`) carries at least `by`. Unknown keys and malformed values invalidate the line.
- Id ownership is by prefix, not by arrival. The caller supplies, for each outbox owner, the id prefixes it may use (the text before the last `-<n>`, for example `el` in `el-4`). An opener (`ask`, `task`, `blocked`), a higher `rev` or a `revoke` counts only when the id's prefix is listed for the outbox that wrote it. An outbox with no listed prefixes, or one the caller does not know, opens and revises nothing. Input order never changes the result.
- The sender of a line is the outbox owner, never its `by` value. A `revoke` closes only from the item's bound outbox. A `done` closes only when the outbox owner is the item's `to`; a `done` with `by=<to>` written in another outbox is ignored.
- Closer precedence is fixed, not read from input order: when several valid closers exist for one item, a `revoke` from the bound outbox beats an owner `answer` or `ruling`, which beats a `done` from the `to`. The winner and `closed_at` are the same whatever order the outboxes are given in.
- The sender name `owner` is reserved. An outbox whose name equals `owner` is never a sender: its `done` and its `answer` or `ruling` close nothing, even for an item whose `to` is `owner` (the default). Such an item closes only by a `revoke` from its bound outbox, or an owner close through the bound outbox or an owner-relay outbox.
- An `answer` or `ruling` with `by=owner` and `re=` closes an item only when it is written in the item's bound outbox, in the outbox of the item's `to`, or in an owner-relay outbox the caller names. An owner close from any other outbox is ignored, walled items included. These closes report `closed_by_source` `outbox`.

## Scoping and errors

- A client outside the caller's grant answers **404 with the same bytes as an unknown client**, never 403.
- Bodies are capped at 64 KB, 256 KB for ingest. Responses carry an ETag and `Cache-Control: no-store`.
- The ceiling for each client is enforced on the server, before serialization; a field above the ceiling is dropped, and serialization fails closed if one survives.

## Example (projected item)

```json
{
  "id": "ob:el-1", "client": "ev", "project": "ev/crewkit-app", "kind": "owner_ask", "class": null,
  "title": "choose retry policy for the sync job", "url": null, "sources": ["ob:el-1"],
  "needs_owner": true, "opened_at": "2026-12-01T09:00:00Z", "waiting_since": "2026-12-01T09:00:00Z",
  "due": "2026-12-01T10:15:00Z", "state": "open", "closed_at": null, "closed_by": null,
  "closed_by_source": null
}
```
