# 发布前的「不许发出去」清单样例。复制成同目录下的 deny_outbound.re，改成你们自己的；share_sync.sh 看到它就自动用。
# 一行一个正则，不分大小写，# 开头是注释。命中的话 kit.py manifest 拒绝、不上传。不查 t / date / evidence / tip_evidence。
# 写你们自己的：消息 / 决策 / 任务单编号、号码说法、角色名、时刻、内部系统名。例（LEISPEC 用的同类规则）：
\bacct\b
account \d
[1-5] ?号
\d{1,2}:\d{2}(:\d{2})?Z
# \bMyCharPrefix\w+
# MSG-\d+
