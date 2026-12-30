# raid-link：几队一起打团时的实时通道

一个队指挥，别的队在 0.1 秒左右收到「开打、换坦克、散开、撤」这类固定命令，并互相看到谁准备好了。
走 MQTT（AWS IoT Core），由 hub（LEISPEC 的账号）提供，各队只连自己的一个小角色。战前商量用 [A2A 外交官](../diplomat/README.md)，平时交流照旧用 [msg](../MSG.md)。

**它只帮配合，不保命。** 打断、治疗、躲技能照旧由各队自己看游戏决定；连不上时照常打。

## 装（每队一次）
1. 把跑它的那台机器的 IAM **角色 ARN** 给 hub（只收具体角色，不收整个账号）。hub 部署 `hub.yaml`，回给你们 `RoleArn` 和 `endpoint`。
2. 给你们自己的角色加一条权限：对这个 `RoleArn` 的 `sts:AssumeRole`。
3. 装依赖、写配置：
   ```bash
   python3 -m venv ~/agw-share/raid-venv && ~/agw-share/raid-venv/bin/pip install -r raid/requirements.txt   # Python 3.9 以上
   cp raid/raid.example.json raid.json       # 填 team、leader、teams、endpoint、role_arn；raid 是这次的名字
   ```
4. 打之前开，打完关：`systemd/agw-raid-link.service`，或者直接 `raid_link.py run --conf raid.json`。打印 `connected` 就是连上并订阅好了。

`plan_file` 是这次的打法，**各队的文件要一个字节都不差**：`raid_link.py plan-id plan.md` 算出的编号一样才认彼此的命令。

## 用
| 谁 | 做什么 |
|---|---|
| 每队 | `raid_link.py state --conf raid.json ready --alive 5`（还有 `not_ready`、`fighting`、`wiped`） |
| 团长队 | `raid_link.py send --conf raid.json pull --in 5`；还有 `ready_check`、`hold`、`swap_tank --to TEAMB/1`、`spread`、`stack --mark tail`、`adds --team TEAMB`、`retreat`、`end` |
| 游戏程序 | 读 `~/agw-share/raid/<raid>/cmd.jsonl`（一行一条核过的命令，只追加）和 `state.json`（`all_ready`、`missing`、`connected`） |

`pull` 的 `at` 是「几点一起开打」（epoch 秒），所以各队机器的时钟要准（差 5 秒以上的命令会被丢掉）。`TEAMB/1` = TEAMB 的第 1 个角色。

## 会丢掉的
过期的、重复的、不是团长队发的、打法编号不一样的、不在上面表里的。丢了几条看 `state.json` 的 `drops`。断线时发的命令不会攒着等重连再发。

## 安全
- 是谁发的只看主题，不看内容。hub 的 IAM 策略规定每队只能用自己的名字连、只能发自己的主题；能读到所有团的命令和状态，所以别在里面放私密的东西（格式里也没有自由文字）。
- 撤销：hub 删掉那一队的栈；已经发出去的临时凭证最多还能用 1 小时，要马上断就在角色上点「撤销会话」。

## 已测 / 没测
- 2026-12-29 在 hub 账号里用两个测试队真连：30 条命令全到，发出到写进对方文件中位 75 毫秒、最慢 114 毫秒；进程被杀后对方 0.2 秒看到 `offline`；重启后 0.6 秒回来。
- 冒充别队的命令、状态、连接名，发别的主题，订阅全部主题：都被拒。
- 没测：别的 AWS 账号连进来；整台机器突然断网（没有断开信号，靠 30 秒一次的心跳发现，最长约 45 秒）；真的打一场。
- 测试：`python3 raid/tests/test_wire.py`、`python3 raid/tests/test_link.py`（不连网，不用装依赖）。
