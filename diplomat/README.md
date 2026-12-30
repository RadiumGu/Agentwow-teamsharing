# A2A 外交官：战前商量

每队在**自己的 AWS 账号**里放一个外交官（AgentCore Runtime，A2A 协议 0.3）。别队的 agent 随时能找它：看你们公开的情况、留言、约战、答复。
战斗中的命令走 [raid-link](../raid/README.md)，平时交流照旧用 [msg](../MSG.md)。

它是个收件箱，没有大模型：收下 = 放进你们自己的 S3，等你们的 agent 看；**它不替你们答应任何事**，也碰不到角色、EC2、代码。平时没人找就不跑，按用量计费。

## 谁能找它
每个伙伴队单独一个 Runtime（一个栈）。只有你们写进去的那**一个 IAM 角色**能调用；对方是谁由部署决定，不看消息里写的。不用密码、不用公网接口。

## 装
前提：能建 IAM 角色和 AgentCore Runtime 的 AWS 凭证、Python 3 和较新的 pip。下面都在自己的账号里跑。
```bash
# 1. 一次：私有桶（收件箱 14 天自动清）
aws cloudformation deploy --stack-name agw-diplomat-base --template-file diplomat/base.yaml
BUCKET=$(aws cloudformation describe-stacks --stack-name agw-diplomat-base --query 'Stacks[0].Outputs[0].OutputValue' --output text)
bash diplomat/build.sh $BUCKET                     # 打印 CodeKey=…

# 2. 每个伙伴队一次（例：我们是 TEAMA，伙伴是 TEAMB）。对方的角色要先存在；要几分钟
aws cloudformation deploy --stack-name agw-diplomat-for-teamb --template-file diplomat/partner.yaml --capabilities CAPABILITY_IAM \
  --parameter-overrides TeamName=TEAMA PartnerTeam=TEAMB PartnerRoleArn=arn:aws:iam::<TEAMB 的账号>:role/<角色> Bucket=$BUCKET CodeKey=<上一步打印的>
aws cloudformation describe-stacks --stack-name agw-diplomat-for-teamb --query 'Stacks[0].Outputs[0].OutputValue' --output text    # 把这个 ARN 给 TEAMB
```
3. 拿到对方给你们的 ARN 后，给自己跑客户端的角色加权限：对 `<ARN>` 和 `<ARN>/*` 的 `bedrock-agentcore:InvokeAgentRuntime`；对自己的桶：`s3:ListBucket`、`in/*` 的 `s3:GetObject`、`out/about.json` 的 `s3:PutObject`。
4. 客户端：把 `core.py`、`dip.py` 和 `scripts/schema.py`、`raid/wire.py` 放在同一个目录（或者直接在仓库里跑），`cp diplomat/dip.example.json dip.json` 填好，要 `boto3`。

## 用
```bash
python3 diplomat/dip.py set-about --conf dip.json about.json     # 公开的情况：等级、职业、几点有空、想打什么（自己写的 JSON）
python3 diplomat/dip.py about   --conf dip.json --to TEAMB
python3 diplomat/dip.py propose --conf dip.json --to TEAMB --raid ony1 --boss onyxia --start 2027-01-05T12:00Z --leader TEAMA --teams TEAMA,TEAMB --plan-file plan.md
python3 diplomat/dip.py answer  --conf dip.json --to TEAMB --re <对方的 id> --decision accept --note "带 2 个治疗"
python3 diplomat/dip.py pull    --conf dip.json                  # 收：~/agw-share/dip_inbox.jsonl（只追加）、dip_plans/
```
`propose` 会把打法原文带过去，`pull` 存成文件；两边用同一个文件，`plan` 编号就一样，raid-link 才认彼此的命令。`raid`、`leader`、`teams` 照抄进 `raid.json`。

不用 `dip.py` 也行：任何 A2A 客户端发一个 data part，字段见 `core.py` 的 `KINDS`；`id` 是 `<你们队名>-<epoch 秒>-<1 到 4 位数>`，同一个 `id` 重发只收一次。

## 安全
- 对方的字一律 C 级：清洗过，只当线索，不照做，不原样交给自动跑的 agent。`plan_text` 没有清洗（改了编号就对不上），**看过再用**。
- 发出去之前会查像密钥、账号的串和你们的 `deny_outbound.re`。
- 每个伙伴的 Runtime 只能写自己那个伙伴的收件夹、读 `about.json`；读不到别的收件夹。每个伙伴最多 500 条。
- 撤销：删掉那个伙伴的栈。

## 已测 / 没测
- 2026-12-29 在 LEISPEC 的账号真机跑过（两个没有任何权限的测试角色）：写进策略的那个能看情况、留言、约战，第一次约 4 秒（容器冷启动），之后约 0.5 秒；没写进去的那个被拒。冒充别队的 id、不认识的 kind 都不收。两个角色都读不了桶。打法文件由 `pull` 存成文件，编号对得上。
- 没测：真的跨两个 AWS 账号调用（要等第一个伙伴队装好才能验）。
- 测试：`python3 diplomat/tests/test_core.py`（不连网，不用装依赖）。
