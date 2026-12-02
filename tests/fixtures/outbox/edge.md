el-30@1 ask to=owner scope=mac needs=owner due=2026-12-01T10:00Z by=ev-lane-1 | baseline
el-31@1 ask to=owner to=hub-1 scope=mac needs=owner due=2026-12-01T10:00Z by=ev-lane-1 | duplicate to
el-32@1 ask to=owner scope=ev-lane-1 scope=ca-lane-1 needs=owner due=2026-12-01T10:00Z by=ev-lane-1 | CANARY-client-a-9 duplicate scope
el-33@1 ask to=owner scope=mac needs=owner needs=none due=2026-12-01T10:00Z by=ev-lane-1 | duplicate needs
el-34@1 ask to=owner scope=mac needs=owner due=2026-12-01T10:00Z due=2026-12-01T11:00Z by=ev-lane-1 | duplicate due
el-35@1 ask to=owner scope=mac needs=owner due=2026-12-01T10:00Z by=ev-lane-1 by=owner | duplicate by
el-36@1 answer to=ev-lane-1 scope=mac needs=none due=2026-12-01T10:00Z re=el-30@1 by=owner via=ev-lane-1 via=hub-1 | duplicate via
el-37@1 answer to=ev-lane-1 scope=mac needs=none due=2026-12-01T10:00Z re=el-30@1 re=el-31@1 by=owner via=ev-lane-1 | duplicate re
el-38@1 ask scope=mac needs=owner due=2026-12-01T10:00Z by=ev-lane-1 | no to
el-39@1 ask to=owner scope=mac due=2026-12-01T10:00Z by=ev-lane-1 | no needs
el-40@1 ack by=x|y
el-41@1 done by=c|x | body
el-42@1 ack by=ev-lane-1 |
el-44@1 blocked to=owner scope=mac needs=owner due=2026-12-01T10:00Z | blocked with to and no by
el-45@1 blocked to=owner by=ev-lane-1 | short blocked with to
el-46@1 ack
el-47@1 done | merged
 el-48@1 ack by=ev-lane-1
note el-49@1 ack by=ev-lane-1
el-50@1 frobnicate by=ev-lane-1
el-51@1 ack by=ev-lane-1 color=red
el-52@1 ask to=owner scope=mac needs=maybe due=2026-12-01T10:00Z by=ev-lane-1 | bad needs
el-53@1 ask to=owner scope=mac needs=owner due=tomorrow by=ev-lane-1 | bad due
el-54@1 ask by=ev-lane-1 | no fields on a non-short kind
el-55@1 task to=ev-lane-1 scope=mac needs=none class=D due=2026-12-01T10:00Z eta=2026-12-01T12:00Z by=owner | optional keys
done el-56@1 by=ev-lane-1 | inverted
ack el-57@1 re=el-30@1
el-58@1 blocked to=owner needs=owner by=ev-lane-1 | no scope
el-59@1 ask to= scope=mac needs=owner due=2026-12-01T10:00Z by=ev-lane-1 | empty value
el-60@1 ask to=owner scope=mac needs=owner due=2026-12-01T10:00Z by=ev-lane-1 via=hub-1 | relayed
el-61@1 info to=owner scope=mac needs=none due=2026-12-01T10:00Z by=ev-lane-1 | info
