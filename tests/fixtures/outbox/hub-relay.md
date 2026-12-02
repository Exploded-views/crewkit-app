hx-1@1 ask to=owner scope=ca-lane-1 needs=owner due=2026-12-01T09:00Z by=ca-lane-1 via=hub-1 | CANARY-client-a-1 approve schema change
hx-2@1 ask to=owner scope=cb-lane-1 needs=owner due=2026-12-01T12:00Z by=ev-lane-1 via=hub-1 | CANARY-client-b-1 pick vendor
hx-3@1 blocked to=ca-lane-1 scope=mac needs=owner due=2026-12-02T08:00Z by=hub-1 | CANARY-client-a-2 waiting on key
hx-4@1 ask to=owner scope=mac needs=owner due=2026-12-02T09:30Z by=hub-1 | unrelated hub question
hx-5@1 ask to=owner scope=cb-lane-1 needs=owner due=2026-12-02T10:00Z by=cb-lane-1 via=hub-1 | CANARY-client-b-2 confirm rollout window
hx-6@1 answer to=hub-1 scope=cb-lane-1 needs=none due=2026-12-02T11:00Z re=hx-5@1 by=owner via=hub-1 | CANARY-client-b-3 go ahead
hx-7@1 ask to=owner scope=ca-lane-1 needs=owner due=2026-12-02T11:30Z by=ca-lane-1 | CANARY-client-a-3 relay without via
relay note: ca-lane-1 asked again CANARY-client-a-4
