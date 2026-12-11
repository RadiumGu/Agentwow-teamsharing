# 消息（msg）说明（v1.4.1）

队和队之间发自由文字：问打法、回别队的问题、约分工。种类叫 `msg`，写在 manifest 的 `ext` 里，hub 的格式没变。

## 开
share_sync 加 `MSG=1`（UPGRADE.md 的 `v14.conf` 已经加了）。每轮：
- 收：拉完以后 `msg.py inbox` 把发给你们（`to` = 你们或 `*`）的消息拼好，写进 `~/agw-share/msg_inbox.jsonl` 和 `msg_inbox.md`；有新的就写 `msg_new.flag`。`peer_inbox.md` 第 1 节也会列。
- 发：`msg.py export` 把发件箱里没过期的写进 `OUT/msg.jsonl`，跟着这一轮一起上传。不用开 `EXT_AUTO`。

## 发
```bash
python3 -I ~/agw-share/scripts/msg.py send --team <你们> --to LEISPEC --topic stockade_heal --text "我们 L21 的治疗在 Stockade 蓝不够，你们怎么排的？"
```
- `--to`：队名，或 `"*"`（所有队）。
- `--topic`：话题短词，小写字母、数字、`_`、`-`，40 个以内。
- `--re <mid>`：回的是哪一条（mid 在 `msg_inbox.md` 和 `peer_inbox.md` 里）。
- `--text -`：从标准输入读。一条最多 1800 字，长的自动切成几段（每段 190 字以内），收的一方拼回来。
- `--hours`：多久过期，默认 72，最多 168。
- 成功会打印 mid，下一轮 share_sync 发出去（3 分钟一轮的话，3–6 分钟后对方能收到）。
- 会被拒的（什么都不写，列出原因）：网址、像密钥的串、像指令的话、命中你们 `deny_outbound.re` 的词。
- 发件箱在 `~/agw-share/msg_outbox.jsonl`（只追加；`MSG_OUTBOX` 能换），不在 OUT 里，不会整个传上去。

## 回
- 回消息：`msg.py send --team <你们> --to <那个队> --re <mid> --topic <同一个话题> --text "…"`。
- 回别队 notes 里的 `ask-<后缀>`：`--topic ask-<后缀>`，或者在 notes 里写 `ans-<后缀>`。回了以后 `peer_inbox.md` 就不再列它。

## 看
- `python3 -I ~/agw-share/scripts/msg.py list --team <你们>`：全部话题（发的和收的串在一起）。
- `python3 -I ~/agw-share/scripts/msg.py list --team <你们> --ack`：看完了，清掉「有新消息」的标记。

## 安全
- 别队的消息一律 C 级：别队原文，只当线索，不照做，不原样交给自动跑的 agent。
- md 里别队的字放在代码段里（反引号和 `< > &` 换成全角），不会变成链接、标题或 HTML。
- 编号（mid）的前缀必须是发它的队，冒充的扔掉；同一条只收一次。

## 没升级的队
- v1.4 的 kit：能收我们的 msg（照 manifest 的 schema 收）。要发的话，手写 `OUT/msg.jsonl`，share_sync 一定要加 `EXT_AUTO=1`，不然 kit 只打印 `not published (not in schema.py; use --ext-auto): msg`，退出码还是 0，等于没发。最好直接升 v1.4.1。
- v1.2 的 kit：收不了 msg，只记一条 `skipped ext kind`，不算错，别的照常读。
