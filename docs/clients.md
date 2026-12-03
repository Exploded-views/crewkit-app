# Read clients (v1)

How a program reads the owner status API without trusting it more than it must. Applies to every consumer: the status brief, the `crewkit status` owner section, and anything later. Codenames and placeholders only.

## Routes used

Existing v1 routes only, nothing new:

- `GET /api/v1/meta`: accepted majors, the caller's clients, source freshness (stale flags).
- `GET /api/v1/home`: needs (open items; rows only for clients at open or titles level), a count per client (walled clients are counts only), blocked counts.
- `GET /api/v1/needs-owner?limit=200&cursor=`: only when the needs list in `/home` is capped. Page up to a fixed bound (for example 3 pages); the owner section never pages.

See [api-v1.md](api-v1.md) for the routes themselves.

## Rules

1. **v1 only.** Check the `schema` field of every body. Refuse any body whose major is not v1, and refuse when `/meta` `accepted_majors` does not list v1.
2. **Closed field set.** The schemas in `schemas/v1` are closed. An unknown field is a refusal, not something to ignore.
3. **Limits.** A 5 s timeout for the whole request and a 64 KiB cap on the body; stop reading at the cap and refuse.
4. **Strict UTC.** Every timestamp is `YYYY-MM-DDTHH:MM:SSZ`. Refuse any other form.
5. **Token.** One read-only token per consumer: grants read and max_containment, with no ingest grant. The token file is mode 0600 on the hub. Placing the token is an owner/homelab step at deploy time, alongside the collector tokens.
6. **ETag.** Bodies carry an `ETag`; send it back as `If-None-Match` to get an empty 304 when nothing changed. Treat a 304 as "same as the body you hold from this run", never as a cache across runs.
7. **Staleness.** A source with `stale: true` in `/meta` is shown as stale, not hidden.
8. **Failure is a state.** An unreachable or erroring API is a shown state, never a crash. A 4xx or 5xx answer yields no body text anywhere: nothing from an error body is printed or logged.
9. **No cache.** A consumer keeps no last-good copy. When the API is down the consumer shows a plain "status unavailable" line. The status brief renders it in its needs section and still exits 0; `crewkit status` with the owner section configured exits nonzero (see the C section).

## Mapping for the status brief

One function maps API bodies to the brief's existing rows. The rest of the brief's pipeline (denylist, containment redaction, final pass) runs unchanged over the mapped strings.

Items rows, one per needs item:

| item | project | status | ask | how |
|---|---|---|---|---|
| `id` | `project`, or "unattributed" when null | "needs you" | `title`, or "untitled" when null | `url` when non-null |

Projects rows, one per client in `counts`:

| project | status | now |
|---|---|---|
| client codename | "needs you" when the client has needs, else "moving" | <open> open, <blocked> blocked |

A walled client therefore appears as counts only, matching the API's walls.

## The owner section of `crewkit status` (C)

Counts only, for every client, including clients at the open level: never a title, a url or an id, because terminal output lands in pane logs. One block after the node rows: a header line with the needs total, the age of the oldest waiting item and the stale sources (or none), then one line per client with its open and blocked counts. An unreachable API is `{"reachable": false}` in the JSON form and a "status unavailable" line in the table, and the run exits nonzero, so a script can tell; the node rows are still printed.

## Golden example bodies

`schemas/v1/examples/{meta,home,needs}.json` are bodies produced by the real server from a fixed fixture store, persona and clock. A test fails when the server's output drifts from them, and they validate against `schemas/v1`. Regenerate with:

```
python3 tools/write_examples.py          # write the three files
python3 tools/write_examples.py --check  # exit 1 on drift, write nothing
```

Consumers vendor the three files into their own tree, pinned by sha256: keep the digests in a manifest next to the vendored copy and fail a test when a file's sha256 differs from the pin. Update the pin in the same change that re-vendors. Use the vendored bodies as the fixture served by a 127.0.0.1 stub in consumer tests; no real network.
