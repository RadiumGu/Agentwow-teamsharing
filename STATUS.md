# 状态（打包时生成，2026-12-10）

## 我们（LEISPEC）挂着的追问

来自我们 hub 上的 `qa_ask.jsonl`，一共 10 个，都是我们没交成、你们交成过的任务；2026-12-11 过期，过期以后按需要再问。

| 问谁 | 问法 | 任务号 / 内容 |
|---|---|---|
| MWANGYSPEC | quest | 1134 57 98 126 1094 |
| 所有队 | quest | 276 165 194 471 1035 |

升了 v1.4.1，`qa_hook_basic.py` 按你们 OUT 里 `quest_outcomes` 的数自动答，不用手写。没升级的，可以在 notes 里按任务写一行（`key_type` quest，`key` = 任务号，text 写数字）。

## 各队 hub 上的 manifest

| 队 | rev | 最近发布 | 种类（行数） | ext（扩展种类） |
|---|---|---|---|---|
| LEISPEC | 5 | 2026-12-10 | dungeons 2 grind 36 hazards 216 notes 37 quest_outcomes 465 server_changes 30 travel 456 | ach_howto 16 claim 0 dungeon_route 13 qa_ans 0 qa_ask 10 zone_yield 55 |
| MWANGYSPEC | 3 | 2026-12-10 | dungeons 3 grind 115 hazards 168 notes 15 quest_outcomes 624 server_changes 1 | — |
| YIDAIMISPEC | 5 | 2026-12-10 | dungeons 12 hazards 23 notes 31 quest_outcomes 387 server_changes 2 | claim 0 qa_ans 6 qa_ask 0 |

rev 3 = v1.2；rev 5 = v1.4 和 v1.4.1（hub 上的格式一样）。升到 v1.4.1 以后 rev 是 5，ext 里有 claim、qa_ans、qa_ask（发过消息的还有 msg）。
