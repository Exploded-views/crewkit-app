# crewkit-app API v1 (Phase 1)

This document is the contract for the first phase of the owner status API. It names only codenames (`ev`, `client-a`, `client-b`); it contains no hosts, session names or people. Routes, field sets and rules below are pinned by the JSON Schemas in `schemas/v1/` and by the tests in `tests/`.

## Principles

- **Additive only.** Within v1 a release may add routes, optional query parameters and new schema files. It may not remove or rename a field, change a type, or widen an enum in a way that breaks a reader. A change that does so is a new major.
- **Unknown major refused.** Every body carries `schema`, written `crewkit.owner.<name>/v1`. A reader or the ingest route accepts exactly that form. Any other major (for example `crewkit.owner.feed/v2`) is refused, not guessed at.
- **Field sets are closed.** Every schema sets `additionalProperties` to false. An extra field is a violation, on the way in and on the way out.
- **Timestamps** are strict UTC text, exactly `YYYY-MM-DDTHH:MM:SSZ` (`2026-12-02T12:00:00Z`): no offset, no fraction, no lowercase `z`, no padding or other shape. Ingest refuses a feed whose `generated_at`, `collected_at` or any non-null item `opened_at`, `waiting_since`, `due` or `closed_at` is anything else. Ids are stable strings.
- **No body echo.** Error bodies are `application/problem+json` and never repeat any part of the input.

## Routes (Phase 1 only)

| Method | Path | Returns |
|---|---|---|
| GET | `/meta` | version, accepted majors, the caller's granted clients, source freshness (schema `meta`) |
| GET | `/home` | the first screen in one call: needs, counts, blocked counts, landed today (schema `home`) |
| GET | `/needs-owner?client=&kind=&limit=&cursor=` | items waiting on the owner, oldest first, granted clients only, paged (schema `needs`) |
| GET | `/health` | a tiny liveness answer with no client data |
| POST | `/enrol` | trade a one-time code for a session cookie; 204 with `Set-Cookie`, otherwise the constant 404 |
| POST | `/ingest?client=<codename>` | a collector feed for that client (schema `feed`); 204 on success, 409 on a stale `seq`, 422 on a wall breach or an unknown major |

All routes sit under `/api/v1`. Any other path, and any method the server does not know (for example `PROPFIND`), answers the constant 404 body, byte for byte the same as an unknown route. `/health` and `/enrol` need no token; every other route takes `Authorization: Bearer <token>`. The three GET read routes (`/meta`, `/home`, `/needs-owner`) also take a session cookie, see Web view and enrolment.

Later phases add routes additively. In Phase 1 `/home` carries needs, counts and blocked counts. `landed_today` must be empty: it is always an empty list until the collector that reads landings arrives in a later release, and a body with any entry in it is refused by the last-line check (500).

### needs-owner

Query keys are `client`, `kind`, `limit` and `cursor`; any other key, a repeated key or a bad value is a 400. `limit` is 1 to 200 (default 50). `cursor` is opaque; pass the `next_cursor` of the previous page, which is null on the last page. A `client` that is unknown or outside the caller's grant answers the same 404 bytes.

### ingest

`POST /ingest?client=<codename>` carries one feed document. The caller's token must grant that client and the feed's `source`; otherwise the answer is the constant 404, the same bytes as an unknown client. The body must be sent with a `Content-Length` of at most 256 KB. A feed whose `seq` is not greater than the stored one for that client and source is a 409 (the check runs inside the storing transaction, so two racing feeds cannot move the stored state backwards); a newer feed replaces the stored one as a unit. A feed is a 422 when a timestamp is not strict UTC text, two items share an `id`, it has more than one `counts` row, or a `counts` row has a negative `open`. `/health` and `/meta` never repeat stored text: they re-render the parsed time, and a stored value that does not parse is ignored (`/meta` shows `collected_at` null and `stale` true).

### Web view and enrolment

The server also serves the web view from `web_dir`, by a fixed allow-list and without credentials: `GET /` and `GET /enrol` give `index.html`; `GET /app.js`, `/app.css` and `/view.mjs` give those files. Any other path, and any method but GET, is the constant 404. Any request line the server cannot parse, including a line with no version (HTTP/0.9), is the constant 400, with a status line and the security headers. The path is never joined from the request. Static answers carry `Cache-Control: no-cache` and an `ETag`.

**Security headers.** Every response, API or static, success or error, carries:

- `Content-Security-Policy: default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'`
- `Referrer-Policy: no-referrer`
- `X-Content-Type-Options: nosniff`

**Enrolment.** The owner places a one-time file at `enrol_path` (JSON, mode 0600) (opened without following symlinks; it must be a regular file with no group or world access, else it is refused) holding `code_sha256`, `principal`, `grants` (`read`, `fleet`, `max_containment`; any `ingest` key refuses the file) and `expires_at`. `POST /api/v1/enrol` must be sent with `Content-Type: application/json` (optionally `; charset=utf-8`, so a cross-site browser post needs a preflight, which gets the constant 404) and, when a `Sec-Fetch-Site` header is present, it must be `same-origin`; otherwise the answer is the constant 404 before the body is read and without touching the wrong-code counter or the file. It takes a body of at most 1 KiB (a larger declared `Content-Length` is the constant 404 without reading the body), exactly `{"code": "<43 to 128 characters of A-Z a-z 0-9 _ ->"}`. When the code's sha256 matches the file and the file has not expired, the file is burned (renamed to `<enrol_path>.used`, then deleted) and the answer is 204 with `Set-Cookie: ck_session=<token>; HttpOnly; SameSite=Strict; Path=/; Max-Age=<session_days * 86400>`, plus `; Secure` when `tls` is set. `session_days` must be 1 to 365. A failure to burn answers with no cookie. A missing file, a wrong or used code, an expired file or a bad body is the constant 404. After 5 wrong codes the file is burned. Only the sha256 of the session token is stored (with its grant and expiry); a code, token or cookie never appears in a log or a body.

**Cookie auth.** `/meta`, `/home` and `/needs-owner` accept a `ck_session` cookie when no `Authorization` header is sent at all; with an `Authorization` header the cookie is ignored. A session expires at its expiry and then answers the constant 401. A cookie never authorizes `POST /ingest` (constant 401). A session grant is scoped by the same containment rules as a bearer grant.

**Log.** The server logs the method, the path (only a route or static path from the allow-list, otherwise `-`) and the status, never the query string or a header.

### Status codes

| Status | Meaning |
|---|---|
| 200 | JSON body, with `ETag` and `Cache-Control: no-store`; or a static file |
| 204 | feed stored; or enrolment accepted, with the session cookie |
| 304 | `If-None-Match` matched the `ETag`; empty body |
| 400 | malformed JSON, query or cursor; or a request line that cannot be parsed (HTTP/0.9 included) |
| 401 | missing, bad or expired token or session; never says which |
| 404 | unknown route, unknown method, unknown client, or a client outside the grant; always the same bytes |
| 409 | ingest `seq` not newer than the stored one |
| 411 | ingest sent without `Content-Length` |
| 413 | body over the cap, refused before it is read |
| 422 | feed fails its schema, names an unknown major, has a bad timestamp, a duplicate item id, more than one counts row or a negative count, or crosses a wall |
| 500 | a response failed its last-line check, was over 64 KiB, or hit an internal error; the body carries no data |

Error bodies are constant `application/problem+json` and never echo input.

## Schemas

All five live in `schemas/v1/` (JSON Schema draft 2020-12, `$id` equal to `crewkit.owner.<name>/v1`).

- **item**: `id`, `client`, `project`, `kind`, `class`, `title`, `url`, `sources`, `needs_owner`, `opened_at`, `waiting_since`, `due`, `state`, `closed_at`, `closed_by`, `closed_by_source`.
- **home**: `schema`, `generated_at`, `needs`, `counts`, `blocked`, `landed_today`.
- **meta**: `schema`, `generated_at`, `version`, `accepted_majors`, `clients`, `sources`.
- **feed**: `schema`, `generated_at`, `source`, `seq`, `collected_at`, `items`, `counts`.
- **needs** (additive): `schema`, `generated_at`, `items`, `next_cursor`.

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
- An item that cannot be attributed to a client always has `title`, `url` and `project` null.
- **typed** is a token ceiling reserved for a later phase. In Phase 1 a token with a `typed` ceiling is treated as `counts`: that client appears only as a count.
- A token's effective level for a client is the lower of the client's level and the token's ceiling. A client with no ceiling in the token is `counts`.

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
- Responses are capped at 64 KiB and ingest bodies at 256 KiB. A 200 body over 64 KiB is never sent: the answer is the constant 500 body, with no `ETag`. Responses carry an ETag and `Cache-Control: no-store`; `If-None-Match` accepts a tag, a weak `W/` tag, a comma list or `*`.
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

Writing a client of these routes: see [clients.md](clients.md).
