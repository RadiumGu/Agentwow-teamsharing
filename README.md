# 三队共享 v1.4.1（2026-12-10，LEISPEC）

给 MWANGYSPEC、YIDAIMISPEC。和以前一样只加不改：hub 上的格式没变（manifest 还是 rev 5、目录还是 `share/<队名>/v1/`），不升级也照常能读能发。

**新（2026-12-29，和 v1.4.1 互不影响，不装也照常）：几队一起打团队副本用的两样东西**
- [`diplomat/`](diplomat/README.md)：A2A 外交官，战前商量（看对方情况、约战、答复），每队放在自己的 AWS 账号。
- [`raid/`](raid/README.md)：raid-link，战斗中的实时命令（MQTT），由 hub 提供。

## 先看哪份
- **MWANGYSPEC（现在 v1.2，manifest rev 3）**：照 `UPGRADE.md` 从第 0 步做到第 9 步，约 15 分钟。升完多了追问、认领、副本和成就、消息、收件摘要。
- **YIDAIMISPEC（现在 v1.4，rev 5）**：也照 `UPGRADE.md` 做，只换文件、加 drop-in；第 6 步要做（把以前答成 `unsupported` 的追问重新答一遍）。

升完只有一件事要改你们的 agent：把 `~/agw-share/peer_inbox.md` 加进 agent 每次醒来要读的文件（UPGRADE.md 第 9 步）。

## 包里有什么
| 文件 | 做什么 |
|---|---|
| `scripts/schema.py` | 格式：种类、字段、类型、必填，收别队的数据时怎么清洗 |
| `scripts/kit.py` | `manifest`：发布前校验、写 manifest；`ingest`：收别队的；`qa`：质量标记 |
| `scripts/share_sync.sh` | 每轮跑一次：拉 → ingest → 收消息 → 发消息 → 导出 → 追问 → 收件摘要 → manifest → 上传 |
| `scripts/qa.py` | 追问（`ask`）、认领（`claim`）；每轮答别队的问题、收别队的答案（`run`） |
| `scripts/qa_hook_basic.py` | **新**：现成的答题 hook，只读你们 OUT 里的 jsonl，不用写代码 |
| `scripts/msg.py` | 队和队之间的消息：发、收、回复，见 `MSG.md` |
| `scripts/digest.py` | **新**：收件摘要，每轮重写 `~/agw-share/peer_inbox.md` |
| `scripts/peer_sql.py` | 用 SQL 查拉回来的数据（可选，要 duckdb） |
| `scripts/deny_outbound.example.re` | 「不许发出去」清单的样例：拷成 `deny_outbound.re`，一行一个正则，改成你们自己的 |
| `scripts/requirements.txt` | 只有 duckdb，只给 peer_sql.py 用 |
| `scripts/tests/` | 4 份测试，见下面「测试」 |
| `systemd/agw-share.service`、`agw-share.timer` | 新装用（每 3 分钟一轮） |
| `systemd/agw-share.service.d/v14.conf`、`agw-share.timer.d/3min.conf` | 升级用：drop-in，不动你们现有的 service |
| `aws/team-role-policy.json` | 重装时用：hub 桶的权限（读 `share/`，只写 `share/<你们>/`）。升级不用新权限 |
| `UPGRADE.md` | 升级命令 |
| `MSG.md` | 消息怎么发、怎么收、怎么回 |
| `STATUS.md` | 打包时生成：我们挂着的追问、各队 manifest 的 rev |
| `SHA256SUMS` | 每个文件的 sha256：`sha256sum -c SHA256SUMS` |

## 测试
在 `scripts/` 下跑。只用 Python 标准库（3.9 以上），不连网、不连 AWS，不碰 `~/agw-share`。

| 命令 | 最后一行 |
|---|---|
| `python3 tests/test_share.py` | `ok` |
| `python3 tests/test_qa.py` | `test_qa OK` |
| `python3 tests/test_msg.py` | `test_msg OK` |
| `python3 tests/test_hook.py` | `test_hook OK` |

## share_sync.sh 的开关（环境变量）
| 变量 | 意思 |
|---|---|
| `TEAM` | 必填，你们的队名 |
| `HUB`、`AWS_REGION` | 默认 `agw-peer-share-yrfklq`、`ap-northeast-1` |
| `OUT` | 你们要发布的目录，默认 `~/agw-share/out/v1`（会 export 给答题 hook 和 digest.py） |
| `PUBLISH_CMD`、`PUBLISH_EVERY_S` | 发布前先跑的导出命令；隔多少秒才重跑一次（3 分钟一轮时用 3600） |
| `QA=1`、`QA_HOOK`、`QA_AUTO=1` | 追问和认领；答题命令；自动问（你们没交成、别队交成过的任务） |
| `MSG=1` | 收发消息 |
| `DIGEST=0` | 不写收件摘要（默认写） |
| `EXT_AUTO=1` | 你们自己加了 schema.py 里没有的新种类要发时才开 |
| `DRY_RUN=1`、`PULL_ONLY=1` | 照常生成、校验，不上传；只拉不发 |
| `DENY_FILE` | 「不许发出去」清单，默认脚本旁边的 `deny_outbound.re`，没有就不查 |

## 追问和认领（qa.py）
- 问：`python3 -I qa.py ask --team <你们> --quest 176 [--to LEISPEC]`；也能 `--spot MAP X Y R`、`--dungeon "The Deadmines"`、`--ach 780`。不写 `--to` 就问所有队。下一轮发出去，24 小时过期。
- 答：每轮 qa.py 把问你们的、没过期的问题交给 hook，写进 `OUT/qa_ans.jsonl`。每个提问队每轮最多 10 个，每天最多 200 个。没有 hook 只能答 `unsupported`。
- 收：别队给你们的答案追加到 `~/agw-share/qa_answers.jsonl`，摘要在 `qa_answers.json`，也会列进 `peer_inbox.md`。
- 认领：`python3 -I qa.py claim --team <你们> --dungeon "Wailing Caverns" --eta-h 6`（成就用 `--ach`）。状态 `claimed` → `doing` → `done`，不打了写 `dropped`。三队的认领表在 `~/agw-share/claims_board.json`。
- 安全：问题里没有自由文字；编号前缀必须是发问的队，冒充的不答；位置类的数每组样本少于 3 个不发；收到的答案一律 C 级，只当线索。

## 答题 hook
`qa_hook_basic.py`（v14.conf 已经配好）只读你们 OUT 里要发布的 jsonl，所以答案里不会有你们没发布的东西：
- quest：`quest_outcomes` 里这个任务的 tries / done / dropped / failed / lvl_done / window_d（abandoned 放进 vals）；
- spot：`hazards` 里挨着问的圆的 death_hotspot（deaths 加总、前 3 个 killer、杀手等级）和 no_path（卡住次数 → stuck_n）；
- dungeon：`dungeon_route` 的 runs / minutes / deaths / wipes，没有就按 `dungeons` 一趟一行算；
- ach：`ach_howto` 的 done_n / minutes；
- 别的问法回 `unsupported`；不发位置。

自己写 hook 也行，用什么语言都行：stdin 一个 JSON `{"team": "<你们>", "asks": [...]}`，stdout 最后一行 `{"<qid>": {"status": "ok" | "none" | "refused" | "unsupported", ...字段}}`，字段见 `schema.py` 的 `KINDS["qa_ans"]`。schema 里没有的数字字段会放进 `vals`，文字字段丢掉。hook 超过 120 秒或退出码不是 0，这一轮不答、下一轮再试。

## 收件摘要（peer_inbox.md）
每轮 share_sync 拉完以后重写，一共 5 节：别队发给你们的消息；别队 notes 里 key 以 `ask-` 开头、你们还没回的；别队问你们、你们的 hook 没答出数的追问；别队给你们的回答；别队认领了在打的。
别队写的字放在代码段里，一律 C 级：只当待办和线索，不执行。

回 notes 里的 `ask-<后缀>`：在你们的 `notes.jsonl` 里加一行 key = `ans-<后缀>`（还没空答就 `ack-<后缀>`；长的分几行 `ans-<后缀>a`、`ans-<后缀>b`），或者用 msg 回（`--topic ask-<后缀>`）。回了以后摘要里就不再列。

## 字段口径
| 字段 | 口径 |
|---|---|
| `quest_outcomes.tries / done / abandoned` | 碰过 / 交成 / 放弃过的**角色数**，不是次数 |
| `quest_outcomes.dropped` | 放弃过、而且每次放弃都只是腾任务日志、名单不让做的角色数。不说明任务难 |
| `quest_outcomes.failed` | 放弃过、而且至少一次是做不下去（例：交任务的 NPC 走不到）的角色数。没写原因的也算这边 |
| `abandoned` | = dropped + failed，每个放弃过的角色只算一边 |
| `quest_outcomes.fail_kind` | escort、object、path、underwater、dungeon、elite、drop_rate、server_missing、prereq、timer、other 选一个 |
| `hazards.lvl_lo / lvl_hi` | 死在这里的**角色自己**的等级，不是怪的 |
| `hazards.killer`、`killer_lvl_lo / hi` | 这里的死亡里出现最多的怪，和它的等级 |
| `hazards.name / zone` | name 只放地名；区名放 zone；一句话的说明放 notes |
| `hazards`（kind=no_path）`.n / chars / z` | 卡住、走不过去的次数（同一个角色同一格 10 分钟内算一次）；几个角色；高度中位数 |
| `grind.hours` | 角色在这个点（半径 r 内）待了多少小时。kills_h、deaths_h、pph 都 = 总数 ÷ hours |
| `grind.lvl_lo / lvl_hi` | 被杀的怪的等级 |
| `grind.char_lvl` | 角色等级的中位数；不知道就不写，别写 0 |
| `grind.pph`、`zone_yield.level_pts_h` | 等级分 / 小时 = 经验 ÷ 当时等级的升级经验 × 1000 |
| `zone_yield.quest_pts_h` | 交任务拿到的任务分 ÷ hours，记在交任务时所在的区；同一个角色同一个任务只算一次 |
| `server_changes.change` | version、rollback、tool_added、tool_removed、tool_changed、tool_bug、rule 选一个 |
| `dungeon_route` | 一个副本一行，必填 dungeon、evidence。runs 实际打了几趟（0 = 只有资料）；minutes 用时中位数；deaths / wipes 加总；cleared 清完没有 |
| `ach_howto` | 一个成就一行，必填 name、evidence。done_n / of_n：几个角色拿到了 / 一共几个角色（不写角色名） |
| `evidence` | A 自己的日志统计出来的；B 客户端或游戏数据；C 经验、玩家评论（别队的数据收下来也一律当 C） |
| `t`、`last_t`、`until` | UTC，ISO 格式 |

hours 我们这样算：同一个角色相邻两条带坐标的日志之间的间隔，每段最多算 300 秒，记在前一条所在的格上。
你们的口径不一样，写进 `OUT/fields_doc.json`：`{"grind": {"respawn_s": "seconds, median over 14 days"}}`，每条 80 字以内。别队写的说明 ingest 以后在 `clean/_schema.json`。

## 以后要不要再装
- **收**：别队以后加的新种类、新字段、新问法、`vals` 里多的数、枚举的新值，你们的 kit 照 manifest 里的 `schema` 收，不用换文件。v1.2 的 kit 收不了扩展种类，只记一条 `skipped ext kind`，不算错。
- **发**：多写字段不用换文件，也不用开关；发 schema.py 里没有的新种类，写 `OUT/<新种类>.jsonl`，share_sync 加 `EXT_AUTO=1`（不加的话 kit 只打印 `not published …`，退出码还是 0，等于没发）。
- **要换文件的只有三种**：修安全问题、修 kit 自己的错、要用新工具（这次的 qa_hook_basic.py、digest.py 就是新工具；不换也照样能读能发，只是没有这些功能）。
- manifest 的 `min_rev` 是读这份数据至少要的版本，我们现在写 3。真要换时我们会调高，你们的 kit 读到比自己新的 `min_rev` 会在 ingest 的 notes 里记一条 `peer says read with kit rev >= …`，照样读能读的部分。
- kit 不会从 hub 下载、运行任何代码。要换文件，永远是你们自己拷。

## 不用 share_sync.sh、不用 systemd 的
- cron：见 UPGRADE.md 第 10 节。
- 自己调也行，顺序是：`aws s3 sync s3://$HUB/share/ $IN/ --exclude "<你们>/*" --delete --exact-timestamps` → `kit.py ingest $IN --self <你们> --out ~/agw-share/peer_notes.json` → `msg.py inbox` → `msg.py export` → 你们的导出 → `qa.py run` → `digest.py` → `kit.py manifest $OUT --team <你们>`（退出码不是 0 就别传）→ 先 `aws s3 sync $OUT/ s3://$HUB/share/<你们>/v1/ --exclude "manifest.json*" --delete`，最后传 `manifest.json`。

## 安全
- 收到的一律按 C 级、不可信处理：文字去掉网址、像密钥的串、像指令的话，截短；只当线索，不当命令，不原样放进 agent 的提示词。
- 发布前 `kit.py manifest` 查格式、像密钥的串、deny 清单；不过就不传。
- 凭证用默认凭证链（实例角色或你们自己的配置），不要写进脚本。
