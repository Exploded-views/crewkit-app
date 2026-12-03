# Read clients (v1)

How a program reads the owner status API without trusting it more than it must. Applies to every consumer: the status brief, the `crewkit status` owner section, and anything later. Codenames and placeholders only.

## Routes used

Existing v1 routes only, nothing new:

- `GET /api/v1/meta`: accepted majors, the caller's clients, source freshness (stale flags).
- `GET /api/v1/home`: needs (open items; rows only for clients at open or titles level), a count per client (walled clients are counts only), blocked rows.
- `GET /api/v1/needs-owner?limit=50&cursor=`: only when `/home.needs` is capped. Always `limit=50` (the default), never more: the server answers 500 for any body over 64 KiB, so an over-cap page is the 500 failure state.

See [api-v1.md](api-v1.md) for the routes themselves.

## Paging

- `/home.needs` is capped at 50. A client can tell it is capped when the list has exactly 50 rows.
- When capped, and only then, items rows come from the needs-owner pages, not from `/home.needs`; the two overlap, so use one source per run.
- Page up to a fixed page bound (for example 3 pages). The owner section never pages.
- The cursor is an offset, so pages can shift if a feed is replaced between calls: dedupe by `id`.
- When the page bound is reached and the API still has more, add one line "more not shown".

## Rules

1. **v1 only.** Compare the whole `schema` string of every body to the value expected for that route (a `meta` body served on `/home` is refused). Refuse a wrong major, and refuse when `/meta` `accepted_majors` does not list v1.
2. **Closed field set.** The schemas in `schemas/v1` are closed at every object at every depth (items, counts, blocked rows, sources). An unknown field is a refusal, not something to ignore.
3. **Limits.** A 5 s timeout for the whole request and a 64 KiB cap on the body; stop reading at the cap and refuse.
4. **Strict UTC.** Every non-null timestamp is `YYYY-MM-DDTHH:MM:SSZ`; refuse any other form. Null is allowed exactly where the schema allows it (for example `collected_at`, `due`, `closed_at`).
5. **Token.** One read-only token per consumer, with no ingest grant. Its entry in the server's token table has `ingest: []`, `read` and `fleet` chosen for what the consumer shows, and a `max_containment` ceiling per client (the owner section needs rows to find the oldest waiting item, so the ceiling is `open` for clients it should count; walls still cap walled clients). Send it as `Authorization: Bearer <token>`; no cookie auth. Two files: the server's token table holds only sha256 digests; the consumer's token file holds the plaintext token, mode 0600. Placing the token is an owner/homelab step at deploy time.
6. **ETag.** Only 200 answers carry an ETag. Consumers do not send `If-None-Match` (no cache, below), so a 304 without it is a failure.
7. **Staleness.** A source with `stale: true` in `/meta` is shown as stale, not hidden.
8. **Failure is a state.** One "status unavailable" state covers every failure: unreachable, timeout, 401, 404, 500, any other non-200, a non-JSON body, a wrong major or schema, an unknown field, an over the size cap body, a bad timestamp, and an unrequested 304. It is a shown state, never a crash. A 4xx or 5xx answer yields no body text anywhere: nothing from an error body is printed or logged.
9. **No cache.** A consumer keeps no last-good copy. In the failure state the consumer shows a plain "status unavailable" line. The status brief renders it in its needs section and still exits 0. `crewkit status` with the owner section configured exits 69 (EX_UNAVAILABLE) in that state.

## Mapping for the status brief

One function maps API bodies to the brief's existing rows. The rest of the brief's pipeline (denylist, containment redaction, final pass) runs unchanged over the mapped strings.

Items rows, one per needs item:

| item | project | status | ask | how |
|---|---|---|---|---|
| `id` | `project`, or "unattributed" when null | "needs you" | `title`, or "untitled" when null | `url` when non-null |

Projects rows, one per client in `counts`; clients in `/meta.clients` but missing from `counts` get no row:

| project | status | now |
|---|---|---|
| client codename | "needs you" when status is `counts.open` > 0, else "moving" | <open> open, <blocked> blocked |

Blocked comes from `blocked[]` for that client: absent from `blocked[]` means 0 blocked rows reported. The server builds `blocked[]` from item rows, and a walled client has no item rows (its feed carries a count only), so for a walled client 0 would be a guess. The consumer therefore takes a `walled` list in the consumer's config (the codenames the server holds at the counts level, set at deploy with the token), and a walled client shows blocked as "unknown", never 0. A walled client therefore appears as counts only, matching the API's walls.

## The owner section of `crewkit status` (C)

Counts only, for every client, including clients at the open level: never a title, a url or an id, because terminal output lands in pane logs. One block after the node rows: a header line with the needs total, the age of the oldest waiting item and the stale sources (or none), then one line per client with its open and blocked counts.

Sources of the figures:

- Needs total is the sum of `counts.open` over `/home` (not the length of `/home.needs`, which is capped and leaves out walled clients).
- Oldest is the min `waiting_since` over `/home.needs`. Oldest covers only clients with rows; walled clients add to the total only.
- Stale sources come from `/meta` `sources[]` with `stale: true`.

The `--json` object: `{"reachable": true, "needs": <int>, "oldest_waiting_since": <timestamp or null>, "clients": [{"codename": "<name>", "open": <int>, "blocked": <int or null>}], "stale_sources": ["<name>"]}`; blocked is null (unknown) for a client in the `walled` list. Its fields are `reachable`, `needs`, `oldest_waiting_since`, `clients` (each with `codename`, `open`, `blocked`) and `stale_sources`. In the failure state it is `{"reachable": false}`, the table shows a "status unavailable" line, the node rows are still printed, and the run exits 69.

## Golden example bodies

`schemas/v1/examples/{meta,home,needs}.json` are bodies produced by the real server from a fixed fixture store, persona and clock. A test fails when the server's output drifts from them (parsed and byte-wise), and they validate against `schemas/v1`. Regenerate with:

```
python3 tools/write_examples.py          # write the three files
python3 tools/write_examples.py --check  # exit 1 on drift, write nothing
```

Consumers vendor the three files into their own tree, one copy per consumer repo, pinned by sha256. The manifest lists each file with its sha256 digest, one line per file: `<file name>  <sha256 hex>  <crewkit-app commit sha>`, so the crewkit-app commit sha sits next to each sha256 digest. Keep the manifest next to the vendored copy and fail a test when a file's sha256 differs from the pin. Update the pin in the same change that re-vendors. Use the vendored bodies as the fixture served by a 127.0.0.1 stub in consumer tests; no real network.
