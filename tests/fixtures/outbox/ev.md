el-1@1 ask to=owner scope=crewkit-app#21 needs=owner due=2026-12-01T10:15Z by=ev-lane-1 | choose retry policy for the sync job
el-2@1 ask to=owner scope=mac needs=owner due=2026-12-01T11:00Z by=ev-lane-1 | which release channel first
el-2@2 ask to=owner scope=mac needs=none due=2026-12-01T11:00Z by=ev-lane-1 | no longer needed, defaulting
el-3@1 ask to=owner scope=mac needs=owner due=2026-12-01T11:30Z by=ev-lane-1 | rename the export flag
revoke el-3@1 by=ev-lane-1 | withdrawn
el-4@1 ask to=owner scope=mac needs=owner due=2026-12-01T14:00Z by=ev-lane-1 | pick the color scheme
el-5@1 answer to=ev-lane-1 scope=mac needs=none due=2026-12-01T15:00Z re=el-4@1 by=owner via=ev-lane-1 | "use the dark one"
el-6@1 task to=ev-lane-1 scope=mac needs=owner due=2026-12-01T16:00Z eta=2026-12-01T18:00Z by=ev-lane-1 | rotate the deploy key
el-6@1 done by=ev-lane-1 | rotated
remember to check the dashboard before the call
see el-1@1 done by=ev-lane-1 for the earlier thread
ack el-1@1 by=ev-lane-1
el-7@1 ask to=owner scope=crewkit-app#12 needs=owner due=2026-12-02T09:00Z by=ev-lane-1 | LAND ASK #12 ready for landing, tests green
el-8@1 ask to=owner scope=crewkit-app#13 needs=owner due=2026-12-02T08:00Z by=ev-lane-1 | LAND ASK #13
el-9@1 ask to=owner scope=mac needs=owner due=2026-12-02T10:00Z by=ev-lane-2 | spoofed attribution, no via
el-10@1 blocked to=owner scope=mac needs=owner due=2026-12-02T11:00Z | waiting on signing cert
