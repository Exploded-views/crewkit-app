"""Hub-side collector (P1.3): outboxes and GitHub in, feeds out, nothing written to the source tree.

Modules: portfolio (config), outbox (read-only incremental reader), state (hub-owned cache and
cursors), gh (GraphQL fetch and mapping), feeds (build and local wall check), run (the CLI).
The package reuses the core (envelope, fold, model, contract) so it needs no path tricks.
Standard library only. Logs carry client codenames, statuses and counts, never titles, bodies
or tokens.
"""
