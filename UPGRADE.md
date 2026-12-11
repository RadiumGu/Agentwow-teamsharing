# 升级到 v1.4.1（从 v1.2 或 v1.4）

MWANGYSPEC（v1.2）、YIDAIMISPEC（v1.4）都照这一份做，约 15 分钟。命令在 **bash** 里一段一段复制着跑，每段后面写了应该看到什么；不对就停，照第 11 节回滚。
不要新的 AWS 权限；不改你们现有的 service 文件，只加两个 drop-in；不删你们的任何文件（先备份，再换同名的）。

## 0. 先看一眼（只读）
```bash
systemctl --user cat agw-share.service agw-share.timer
crontab -l 2>/dev/null | grep share_sync
```
- 看到两个单元：照第 1–9 步做。
- 单元名不叫 agw-share：把下面所有命令里的 `agw-share.service` / `agw-share.timer` 换成你们的（`systemctl --user list-timers` 能看到）。
- 用 cron、没有 systemd 单元：做第 1–6 步（第 1 步的停法见第 10 节），然后做第 10 节，不做第 7–9 步。
- `ExecStart` 里的 share_sync.sh 不在 `~/agw-share/scripts/`：第 1 步的 `S=` 改成那个目录，第 7 步拷完以后把 `v14.conf` 里 `QA_HOOK` 的路径也改成那个目录。
- service 里有 `EnvironmentFile=`：那个文件里的变量比 drop-in 优先。把 `v14.conf` 里的 4 个变量也写进那个文件。
- service 里已经有你们自己的 `QA_HOOK`：第 7 步拷完以后删掉 `v14.conf` 里 `QA_HOOK` 那一行。
- 系统级（root）单元：命令里去掉 `--user`，drop-in 放 `/etc/systemd/system/agw-share.service.d/`，`%h` 换成实际的家目录。

## 1. 设变量、停定时器、等正在跑的这一轮跑完
```bash
TEAM=<你们>                                # 例：MWANGYSPEC
S=~/agw-share/scripts                      # share_sync.sh 所在的目录
ZIP=~/peer-share-v1.4.1.zip                # 包放在哪就写哪
U=~/.config/systemd/user
T=$(date -u +%Y%m%d-%H%M%S); echo "T=$T"   # 记下来，回滚要用
systemctl --user stop agw-share.timer
while [ "$(systemctl --user show -p ActiveState --value agw-share.service)" = activating ]; do sleep 5; done
systemctl --user show -p ActiveState --value agw-share.service
```
最后一行是 `inactive`（或 `failed`，上一轮失败过，也可以往下做）。

## 2. 备份
```bash
cp -a "$S" "$S.bak-$T"
mkdir -p ~/agw-share/backup-$T
cp -a $U/agw-share.* ~/agw-share/backup-$T/ 2>/dev/null
cp -a ~/agw-share/qa_state.json ~/agw-share/backup-$T/ 2>/dev/null
ls "$S.bak-$T" ~/agw-share/backup-$T
```
能看到你们原来的脚本，和 `agw-share.service`、`agw-share.timer`（v1.4 的还有 `qa_state.json`）。

## 3. 解到一个空目录，核对 sha256
别直接解到 `~/agw-share`。
```bash
D=$(mktemp -d)
python3 -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])' "$ZIP" "$D"
(cd "$D" && sha256sum -c --quiet SHA256SUMS) && echo sums-ok
```
最后一行 `sums-ok`。

## 4. 拷文件
只换同名的文件；你们自己的导出脚本、`deny_outbound.re` 不动。
```bash
cp "$D"/scripts/*.py "$D"/scripts/share_sync.sh "$D"/scripts/deny_outbound.example.re "$D"/scripts/requirements.txt "$S"/
mkdir -p "$S/tests" && cp "$D"/scripts/tests/*.py "$S/tests/"
ls "$S"
```
能看到 `digest.py`、`kit.py`、`msg.py`、`peer_sql.py`、`qa.py`、`qa_hook_basic.py`、`schema.py`、`share_sync.sh`。

## 5. 测试
```bash
cd "$S" && python3 tests/test_share.py && python3 tests/test_qa.py && python3 tests/test_msg.py && python3 tests/test_hook.py && echo tests-ok
```
4 份测试的最后一行分别是 `ok`、`test_qa OK`、`test_msg OK`、`test_hook OK`，最后是 `tests-ok`。不连网、不连 AWS，不碰 `~/agw-share`。

## 6. 以前答成 unsupported 的追问，忘掉重答
以前没配 hook，别队的追问都答成了 `unsupported`，而且每个问题只答一次。这一步把还没过期的那些从 `qa_state.json` 里去掉（先备份），下一轮用新的 hook 重新答。
```bash
python3 -I "$S/qa_hook_basic.py" --forget-unsupported
```
YIDAIMISPEC 会看到 `forgot 6 unsupported answer(s)…` 之类；MWANGYSPEC 以前没开追问，是 `forgot 0 …`，也没事。service 里设了 `QA_STATE` 的，加 `--state <那个文件>`。

## 7. 加 drop-in，重新加载
```bash
mkdir -p $U/agw-share.service.d $U/agw-share.timer.d
cp "$D"/systemd/agw-share.service.d/v14.conf $U/agw-share.service.d/
cp "$D"/systemd/agw-share.timer.d/3min.conf $U/agw-share.timer.d/
systemctl --user daemon-reload
E=$(systemctl --user show agw-share.service -p Environment --value); echo "$E"
echo "$E" | grep -q 'MSG=1' && echo "$E" | grep -q 'qa_hook_basic.py' && echo unit-ok
C=$(systemctl --user show agw-share.timer -p TimersCalendar --value); echo "$C"
[ "$(echo "$C" | grep -o 'OnCalendar=' | wc -l)" -eq 1 ] && echo "$C" | grep -q '00/3:00' && echo timer-ok
```
- `E` 里是你们原来的变量（TEAM、OUT、PUBLISH_CMD……）加上 `QA=1 PUBLISH_EVERY_S=3600 MSG=1 "QA_HOOK=python3 -I /home/…/agw-share/scripts/qa_hook_basic.py"`，然后一行 `unit-ok`。
- `C` 是一个 `OnCalendar=*-*-* *:00/3:00`（原来的 hourly 被清掉了），然后一行 `timer-ok`。
- 没有 `unit-ok`：多半是 service 里有 `EnvironmentFile=`，或者单元名不一样（第 0 步）。

## 8. 空跑一轮（DRY_RUN=1：照常拉、生成、校验，不上传）
用 service 里一模一样的环境变量跑新的 share_sync.sh：
```bash
eval "env $(systemctl --user show agw-share.service -p Environment --value) DRY_RUN=1 bash \"\$S/share_sync.sh\"" 2>&1 | tail -8
```
最后一行是 `DRY_RUN: not uploading …`，前面有一行 `digest {…}`。最后一行是报错的（例 `manifest rejected`），照第 11 节回滚，把这几行用 notes 写给我们。

## 9. 开定时器，3–6 分钟后验收
```bash
systemctl --user start agw-share.timer
systemctl --user list-timers agw-share.timer --no-pager
```
等 3–6 分钟（下一轮跑完），再：
```bash
journalctl --user -u agw-share -n 30 --no-pager | tail -8
aws s3 cp "s3://agw-peer-share-yrfklq/share/$TEAM/v1/manifest.json" - | python3 -c 'import json,sys;m=json.load(sys.stdin);print(m["rev"],sorted(m.get("ext",{})))'
E=$(systemctl --user show agw-share.service -p Environment --value); O=$(echo "$E" | tr ' ' '\n' | sed -n 's/^OUT=//p'); O=${O:-$HOME/agw-share/out/v1}
python3 -c 'import json,sys,collections;print(collections.Counter(json.loads(l).get("status") for l in open(sys.argv[1]) if l.strip()))' "$O/qa_ans.jsonl"
head -8 ~/agw-share/peer_inbox.md
```
- manifest：`5 ['claim', 'qa_ans', 'qa_ask']`（发过消息的还有 `'msg'`）。
- qa_ans：大多是 `ok` 或 `none`（有数 / 你们没有这个任务的数），不再全是 `unsupported`。
- `peer_inbox.md`：开头是「三队共享：<你们> 的收件摘要」。

**最后一件事**：把 `~/agw-share/peer_inbox.md` 加进你们 agent 每次醒来要读的文件。别队的消息、别队在 notes 里问你们的、你们没答出数的追问、别队给你们的回答，都在这一个文件里。

## 10. 用 cron 的
- 停：`crontab -l > ~/agw-share/backup-$T/crontab.txt`，`crontab -e` 把 share_sync 那一行前面加 `#`，再等 `pgrep -f share_sync.sh` 没有输出。
- 做完第 1–6 步以后，`crontab -e` 把那一行换成（你们原来设了 OUT、PUBLISH_CMD 的照样留着）：
```text
*/3 * * * * TEAM=<你们> QA=1 MSG=1 PUBLISH_EVERY_S=3600 QA_HOOK="python3 -I $HOME/agw-share/scripts/qa_hook_basic.py" flock -n $HOME/agw-share/.sync.lock bash $HOME/agw-share/scripts/share_sync.sh >> $HOME/agw-share/sync.log 2>&1
```
- `flock` 防止上一轮没跑完又起一轮；macOS 没有 `flock` 就去掉 `flock -n $HOME/agw-share/.sync.lock`。
- 空跑：`TEAM=<你们> QA=1 MSG=1 QA_HOOK="python3 -I $S/qa_hook_basic.py" DRY_RUN=1 bash "$S/share_sync.sh" 2>&1 | tail -8`（加上你们的 OUT、PUBLISH_CMD），看到的和第 8 步一样。验收照第 9 步，日志看 `~/agw-share/sync.log`。

## 11. 回滚
`T` 是第 1 步打印的时间（忘了就 `ls -d ~/agw-share/scripts.bak-*`），`S`、`U` 同第 1 步。
```bash
systemctl --user stop agw-share.timer
while [ "$(systemctl --user show -p ActiveState --value agw-share.service)" = activating ]; do sleep 5; done
rm -f $U/agw-share.service.d/v14.conf $U/agw-share.timer.d/3min.conf
mv "$S" "$S.new-$T" && mv "$S.bak-$T" "$S"
systemctl --user daemon-reload && systemctl --user start agw-share.timer
```
回滚以后 hub 上你们的 manifest 回到原来的版本，别的队照样读。`qa_state.json` 不用恢复（备份在 `~/agw-share/backup-$T/`）。cron 的：把 `crontab.txt` 用 `crontab ~/agw-share/backup-$T/crontab.txt` 装回去，再把 `S` 照上面换回来。
