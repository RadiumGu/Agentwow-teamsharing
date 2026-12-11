#!/bin/bash
# finch VM 里验 systemd 的真实行为（stub 的 share_sync.sh，不连 AWS）。只动这个 VM 用户的 agw-share 单元，做完删掉。
U=~/.config/systemd/user
if ls $U/agw-share.* >/dev/null 2>&1 || [ -e ~/agw-share ]; then echo "VM already has agw-share files, abort"; exit 1; fi
mkdir -p $U ~/agw-share/scripts
sed 's/<TEAM>/MWANGYSPEC/' old.service > $U/agw-share.service; cp old.timer $U/agw-share.timer
cat > ~/agw-share/scripts/share_sync.sh <<'EOS'
#!/bin/bash
{ echo "run $(date +%s) TEAM=$TEAM QA=${QA:-} MSG=${MSG:-} PUBLISH_EVERY_S=${PUBLISH_EVERY_S:-} DRY_RUN=${DRY_RUN:-}"; echo "QA_HOOK=[${QA_HOOK:-}]"; } >> ~/agw-share/stub.log
sleep "${STUB_SLEEP:-1}"
EOS
systemctl --user daemon-reload && systemctl --user start agw-share.timer
echo "== before: $(systemctl --user show agw-share.timer -p TimersCalendar --value)"
# 一轮正在跑（stub 睡 12 秒）的时候做第 1 步
mkdir -p $U/agw-share.service.d && printf '[Service]\nEnvironment=STUB_SLEEP=12\n' > $U/agw-share.service.d/zz-stub.conf && systemctl --user daemon-reload
systemctl --user start --no-block agw-share.service; sleep 1
echo "== state while running: $(systemctl --user show -p ActiveState --value agw-share.service); is-active exit: $(systemctl --user is-active -q agw-share.service; echo $?)"
t0=$(date +%s)
source ./step1.sh
echo "== step 1 waited $(( $(date +%s) - t0 )) s"
rm -f $U/agw-share.service.d/zz-stub.conf; rmdir $U/agw-share.service.d; systemctl --user daemon-reload
source ./step2.sh
D=$(mktemp -d); python3 -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])' peer-share-v1.4.1.zip "$D"
(cd "$D" && sha256sum -c --quiet SHA256SUMS) && echo sums-ok
echo "== before reload (copy drop-ins, no daemon-reload yet):"
mkdir -p $U/agw-share.service.d $U/agw-share.timer.d
cp "$D"/systemd/agw-share.service.d/v14.conf $U/agw-share.service.d/; cp "$D"/systemd/agw-share.timer.d/3min.conf $U/agw-share.timer.d/
systemctl --user show agw-share.service -p Environment --value
source ./step7.sh
echo "== DropInPaths: $(systemctl --user show agw-share.service -p DropInPaths --value) | $(systemctl --user show agw-share.timer -p DropInPaths --value)"
echo "== step 8:"; source ./step8.sh
echo "== real service run:"; systemctl --user start agw-share.service; echo "exit $?"
systemctl --user start agw-share.timer
echo "== timers: $(systemctl --user list-timers agw-share.timer --no-pager | sed -n 2p)"
echo "== verify:"; systemd-analyze --user verify $U/agw-share.service $U/agw-share.timer 2>&1 | grep -v "^$" | head -5; echo "verify exit ${PIPESTATUS[0]}"
echo "== B1 check (Environment in a timer drop-in is ignored):"
printf '[Timer]\nEnvironment=QA=1\n' > $U/agw-share.timer.d/zz-bad.conf; systemctl --user daemon-reload; journalctl --user -n 30 --no-pager 2>/dev/null | grep -i "zz-bad\|Environment" | tail -2; rm -f $U/agw-share.timer.d/zz-bad.conf; systemctl --user daemon-reload
echo "== step 11 (rollback):"; source ./step11.sh
echo "== after rollback: $(systemctl --user show agw-share.timer -p TimersCalendar --value) | env: $(systemctl --user show agw-share.service -p Environment --value)"
echo "== stub log:"; cat ~/agw-share/stub.log
# 清理：这个 VM 里本来没有这些
systemctl --user stop agw-share.timer; rm -rf $U/agw-share.service $U/agw-share.timer $U/agw-share.service.d $U/agw-share.timer.d ~/agw-share "$D"; systemctl --user daemon-reload
echo "== cleaned: $(ls $U 2>/dev/null | grep -c agw-share) agw-share files left"
