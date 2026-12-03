hx-101@1 ask to=owner scope=ca-lane-1 needs=owner due=2026-12-01T09:00Z by=ca-lane-1 via=hub-1 | CANARY-client-a-1 approve schema change
hx-102@1 ask to=owner scope=cb-lane-1 needs=owner due=2026-12-01T12:00Z by=cb-lane-1 via=hub-1 | CANARY-client-b-1 pick vendor
hx-103@1 ask to=owner scope=mac needs=owner due=2026-12-02T09:30Z by=hub-1 | unrelated hub question
hx-104@1 answer to=hub-1 scope=cb-lane-1 needs=none due=2026-12-02T11:00Z re=hx-102@1 by=owner via=hub-1 | CANARY-client-b-2 go ahead
hx-105@1 ask to=owner scope=cb-lane-1 needs=owner due=2026-12-02T11:30Z by=cb-lane-1 via=hub-1 | CANARY-client-b-3 confirm rollout window
