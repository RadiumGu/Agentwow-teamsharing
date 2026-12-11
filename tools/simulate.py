#!/usr/bin/env python3
"""v1.4.1 升级模拟：两个假 HOME（MWANGYSPEC 从 v1.2 的文件起步，YIDAIMISPEC 从 v1.4 的文件起步），假 aws（本地假桶，hub 快照的拷贝）、
假 systemctl（daemon-reload 才生效、drop-in、%h、Environment / OnCalendar 的覆盖规则）。命令直接从 zip 里的 UPGRADE.md 抽出来跑
（第 0–9 步一个 bash 进程，<你们> 换成队名；第 9 步中间用假 systemctl fire 代替「等 3 分钟」），然后查结果；最后照第 11 节回滚再查一遍。
只写 BUILD/sim/run/ 下面；线上的 kit 只用 -B -I 读着跑（不写 __pycache__）。

  ~/.venvs/agentwow-obs/bin/python -B sim/simulate.py [--build ~/agw-obs-tmp/peer141]
"""
import argparse
import collections
import filecmp
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile

sys.dont_write_bytecode = True
HOME0 = os.path.expanduser("~")
HUB = "agw-peer-share-yrfklq"
PY = "/usr/bin/python3"
TEAMS = (("MWANGYSPEC", "v12", 3), ("YIDAIMISPEC", "v14", 5))
BAD = ("command not found", "Traceback", "No such file", "REFUSED", "Failed to", "Unknown key", "not loaded", "Permission denied")
FAILS = []


def check(cond, what):
    print(("  ok   " if cond else "  FAIL ") + what, flush=True)
    if not cond:
        FAILS.append(what)


def blocks(md):
    """UPGRADE.md → {步骤号: [bash 代码块]}。"""
    out, step = collections.defaultdict(list), None
    for m in re.finditer(r"^## (\d+)\.|^```bash\n(.*?)^```", md, re.S | re.M):
        if m.group(1):
            step = int(m.group(1))
        else:
            out[step].append(m.group(2))
    return out


def jl(p):
    return [json.loads(x) for x in open(p, encoding="utf-8") if x.strip()] if os.path.exists(p) else []


def aws_records(root):
    return jl(os.path.join(root, "aws.log"))


def ingest(kit, hubshare, me, out, home):
    os.makedirs(out, exist_ok=True)
    p = subprocess.run([PY, "-B", "-I", kit, "ingest", hubshare, "--self", me, "--out", os.path.join(out, "peer_notes.json")],
                       capture_output=True, text=True, timeout=300, env={"HOME": home, "PATH": "/usr/bin:/bin"})
    if p.returncode:
        return None, p.stderr[-300:]
    return json.load(open(os.path.join(out, "peer_notes.json"), encoding="utf-8")).get("teams") or {}, ""


def team_ok(teams, t):
    x = (teams or {}).get(t) or {}
    rej = sum(int(k.get("rejected") or 0) for k in (x.get("kinds") or {}).values())
    return bool(x.get("ok")) and not x.get("errors") and rej == 0, f"ok={x.get('ok')} errors={len(x.get('errors') or [])} rejected={rej} rev={x.get('rev')}"


def sim(build, team, old, old_rev, zp, upg):
    print(f"\n=== {team}: start from {old} files", flush=True)
    root = os.path.join(build, "sim", "run", team)
    shutil.rmtree(root, ignore_errors=True)
    home, tmp, bin_ = os.path.join(root, "home"), os.path.join(root, "tmp"), os.path.join(build, "sim", "bin")
    hubshare = os.path.join(root, "hub", HUB, "share")
    os.makedirs(tmp)
    shutil.copytree(os.path.join(build, "hubsnap"), hubshare)
    S = os.path.join(home, "agw-share", "scripts")
    shutil.copytree(os.path.join(build, "old", old, "scripts"), S)
    U = os.path.join(home, ".config", "systemd", "user")
    os.makedirs(U)
    for f in ("agw-share.service", "agw-share.timer"):
        s = open(os.path.join(build, "old", old, "systemd", f), encoding="utf-8").read().replace("<TEAM>", team)
        open(os.path.join(U, f), "w", encoding="utf-8").write(s)
    out = os.path.join(home, "agw-share", "out", "v1")
    os.makedirs(out)
    src = os.path.join(build, "hubsnap", team, "v1")
    for f in os.listdir(src):
        if f.endswith(".jsonl"):
            shutil.copy2(os.path.join(src, f), out)
    shutil.copy2(zp, os.path.join(home, os.path.basename(zp)))
    env = {"HOME": home, "PATH": f"{bin_}:/usr/bin:/bin", "LANG": "C.UTF-8", "SIMROOT": root, "TMPDIR": tmp,
           "AWS_ACCESS_KEY_ID": "AKIAXXXXXXXXXXXXXXXX", "AWS_SECRET_ACCESS_KEY": "invalid", "AWS_SESSION_TOKEN": "invalid",
           "AWS_CONFIG_FILE": "/dev/null", "AWS_SHARED_CREDENTIALS_FILE": "/dev/null", "AWS_EC2_METADATA_DISABLED": "true"}

    def sh(cmd, log=None):
        p = subprocess.run(["bash", "-c", cmd], env=env, cwd=home, capture_output=True, text=True, timeout=1800)
        if log:
            open(os.path.join(root, log), "w").write(p.stdout + "\n--- stderr ---\n" + p.stderr)
        return p

    w = sh("command -v aws systemctl journalctl crontab").stdout.split()
    if not all(x.startswith(bin_ + "/") for x in w) or len(w) != 4:
        sys.exit(f"SAFETY: tools not all fake: {w}")   # 不往下跑：不能碰真的 hub、真的 systemd

    # 升级前：照旧的单元跑一轮（v1.4 的会把 LEISPEC 的追问答成 unsupported，和 hub 上一样）
    sh("systemctl --user daemon-reload && systemctl --user start agw-share.timer")
    p = sh("systemctl --user fire agw-share.timer")
    m0 = json.load(open(os.path.join(hubshare, team, "v1", "manifest.json")))
    check(p.returncode == 0 and m0.get("rev") == old_rev, f"old {old} round: exit {p.returncode}, hub manifest rev {m0.get('rev')} ext {sorted(m0.get('ext') or {})}")
    st0 = json.load(open(os.path.join(home, "agw-share", "qa_state.json"))) if os.path.exists(os.path.join(home, "agw-share", "qa_state.json")) else {}
    uns0 = sum(1 for r in (st0.get("out") or {}).values() if r.get("status") == "unsupported")
    print(f"  info old qa_state: {uns0} unsupported answers", flush=True)
    snap_old = {f: open(os.path.join(S, f), "rb").read() for f in os.listdir(S) if os.path.isfile(os.path.join(S, f))}

    # LEISPEC 发一条消息给这个队（线上 msg.py / kit.py，-B -I，HOME 在模拟目录）
    leis = os.path.join(root, "leis")
    lout = os.path.join(leis, "out")
    shutil.copytree(os.path.join(hubshare, "LEISPEC", "v1"), lout)
    live = os.path.join(HOME0, "agw-v2", "share")
    lenv = {"HOME": leis, "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
    ob = os.path.join(leis, "outbox.jsonl")
    r1 = subprocess.run([PY, "-B", "-I", os.path.join(live, "msg.py"), "send", "--team", "LEISPEC", "--to", team, "--topic", "v141_hello",
                         "--text", "升级测试：这是 LEISPEC 发的一条消息，收到就在 peer_inbox.md 第 1 节。", "--outbox", ob], env=lenv, capture_output=True, text=True)
    r2 = subprocess.run([PY, "-B", "-I", os.path.join(live, "msg.py"), "export", "--out", lout, "--team", "LEISPEC", "--outbox", ob],
                        env=lenv, capture_output=True, text=True)
    r3 = subprocess.run([PY, "-B", "-I", os.path.join(live, "kit.py"), "manifest", lout, "--team", "LEISPEC"], env=lenv, capture_output=True, text=True)
    lmid = r1.stdout.strip().splitlines()[-1] if r1.stdout.strip() else ""
    for f in os.listdir(lout):
        shutil.copy2(os.path.join(lout, f), os.path.join(hubshare, "LEISPEC", "v1", f))
    check(r1.returncode == r2.returncode == r3.returncode == 0, f"LEISPEC sends a msg to {team}: {lmid} ({r3.stdout.strip()[:60]})")

    # 第 0–9 步，照 UPGRADE.md 原文
    parts = []
    for n in range(0, 10):
        for i, b in enumerate(upg.get(n, [])):
            b = b.replace("<你们>", team)
            parts.append(f'echo "@@STEP {n}.{i} aws=$(wc -l < "$SIMROOT/aws.log")"\n{b}')
            if n == 9 and i == 0:
                parts.append('echo "@@FIRE"; systemctl --user fire agw-share.timer; echo "@@FIRE exit $?"')
    parts.append('echo "@@END aws=$(wc -l < "$SIMROOT/aws.log")"')
    script = "\n".join(parts)
    open(os.path.join(root, "upgrade.sh"), "w").write(script)
    p = sh(script, "upgrade.log")
    o = p.stdout
    allout = o + p.stderr
    for mk in ("sums-ok", "tests-ok", "unit-ok", "timer-ok", "DRY_RUN: not uploading", "@@FIRE exit 0"):
        check(mk in o, f"upgrade output has {mk!r}")
    bad = [b for b in BAD if b in allout]
    check(not bad, f"no error words in upgrade output {bad}")
    fm = re.search(r"forgot (\d+) unsupported", o)
    check(fm and int(fm.group(1)) == uns0, f"--forget-unsupported forgot {fm.group(1) if fm else '?'} (old state had {uns0})")
    acc = re.search(r"^5 \[(.*)\]$", o, re.M)
    check(acc and all(k in acc.group(1) for k in ("'claim'", "'qa_ans'", "'qa_ask'")), f"step 9 acceptance line: {acc.group(0) if acc else 'missing'}")
    tests = re.findall(r"^(ok|test_qa OK|test_msg OK|test_hook OK)$", o, re.M)
    check(tests == ["ok", "test_qa OK", "test_msg OK", "test_hook OK"], f"step 5 test last lines {tests}")
    tl = re.search(r"T=(\d{8}-\d{6})", o)
    T = tl.group(1) if tl else ""
    check(os.path.isdir(S + ".bak-" + T) and os.path.exists(os.path.join(home, "agw-share", "backup-" + T, "agw-share.service")), f"backups made (T={T})")

    # 假 aws 的记录：只写自己的前缀；先数据、最后 manifest；DRY_RUN 那一步不写
    recs = aws_records(root)
    marks = {m.group(1): int(m.group(2)) for m in re.finditer(r"@@STEP (\d+\.\d+) aws=(\d+)", o)}
    dry = [r for r in recs[marks.get("8.0", 0):marks.get("9.0", 0)] if r["writes"] or r["deletes"]]
    check("8.0" in marks and not dry, f"step 8 (DRY_RUN) wrote nothing to the hub ({len(dry)} writes)")
    keys = [k for r in recs for k in r["writes"] + r["deletes"]]
    check(keys and all(k.startswith(f"share/{team}/v1/") for k in keys), f"all {len(keys)} hub writes/deletes under share/{team}/v1/")
    pend, order_ok = False, True
    for r in recs:
        up = r["op"] == "sync" and r["args"][1].startswith("s3://")
        if r["op"] == "sync" and r["args"][0].startswith("s3://") and pend:
            order_ok = False
        if up:
            pend = True
            order_ok &= not any(k.endswith("manifest.json") for k in r["writes"])
        if r["op"] == "cp" and r["args"][1].startswith("s3://"):
            order_ok &= r["args"][1].endswith("/manifest.json") and pend
            pend = False
    check(order_ok and not pend, "every round: data first, manifest last")

    m1 = json.load(open(os.path.join(hubshare, team, "v1", "manifest.json")))
    check(m1.get("rev") == 5 and {"claim", "qa_ans", "qa_ask"} <= set(m1.get("ext") or {}), f"hub manifest now rev {m1.get('rev')} ext {sorted(m1.get('ext') or {})}")
    ans = jl(os.path.join(out, "qa_ans.jsonl"))
    cnt = collections.Counter(r.get("status") for r in ans)
    asks = [r for r in jl(os.path.join(hubshare, "LEISPEC", "v1", "qa_ask.jsonl")) if r.get("to") in (team, "*")]
    check(len(ans) == len(asks) and not cnt.get("unsupported"), f"qa_ans {len(ans)} rows for {len(asks)} LEISPEC asks: {dict(cnt)}")
    okq = [r for r in ans if r.get("status") == "ok"]
    print(f"  info answered with numbers: {[(r.get('quest'), r.get('tries'), r.get('done')) for r in okq][:10]}", flush=True)
    pi = os.path.join(home, "agw-share", "peer_inbox.md")
    pit = open(pi, encoding="utf-8").read() if os.path.exists(pi) else ""
    check("收件摘要" in pit and lmid and lmid in pit, f"peer_inbox.md written, lists LEISPEC msg {lmid}")
    dg = re.findall(r"^digest (\{.*\})$", open(os.path.join(root, "journal.log")).read(), re.M)
    print(f"  info last digest: {dg[-1] if dg else None}", flush=True)
    inbox = jl(os.path.join(home, "agw-share", "msg_inbox.jsonl"))
    check(any(r.get("mid") == lmid for r in inbox), f"msg_inbox.jsonl has {lmid}")

    # 这个队用 msg 回 LEISPEC（照 MSG.md），下一轮发出去；LEISPEC 线上的 kit + msg.py 收得到；旧 kit（v1.2 / v1.4）收这个队 0 错
    p = sh(f'python3 -I ~/agw-share/scripts/msg.py send --team {team} --to LEISPEC --re {lmid} --topic v141_hello --text "收到，{team} 已经装好 v1.4.1。"'
           ' && systemctl --user fire agw-share.timer')
    m2 = json.load(open(os.path.join(hubshare, team, "v1", "manifest.json")))
    check(p.returncode == 0 and "msg" in (m2.get("ext") or {}), f"{team} reply published: ext {sorted(m2.get('ext') or {})}")
    teams, err = ingest(os.path.join(live, "kit.py"), hubshare, "LEISPEC", os.path.join(leis, "in"), leis)
    ok, d = team_ok(teams, team)
    check(ok, f"live LEISPEC kit ingests {team}: {d} {err}")
    p = subprocess.run([PY, "-B", "-I", os.path.join(live, "msg.py"), "inbox", "--team", "LEISPEC", "--clean", os.path.join(leis, "in", "clean"),
                        "--home", leis, "--outbox", ob], env=lenv, capture_output=True, text=True)
    li = jl(os.path.join(leis, "msg_inbox.jsonl"))
    check(any(r.get("src_team") == team and r.get("re") == lmid for r in li), f"LEISPEC msg.py inbox got the reply from {team} ({len(li)} msgs)")
    for ov in ("v12", "v14"):
        teams, err = ingest(os.path.join(build, "old", ov, "scripts", "kit.py"), hubshare, "LEISPEC", os.path.join(root, f"old-{ov}-in"), leis)
        ok, d = team_ok(teams, team)
        check(ok, f"old {ov} kit ingests upgraded {team}: {d} {err}")
    # 三队都用新 kit 收这个桶（升级后的这个队 + 另两队今天的文件）
    newkit = os.path.join(S, "kit.py")
    for me in ("LEISPEC", "MWANGYSPEC", "YIDAIMISPEC"):
        teams, err = ingest(newkit, hubshare, me, os.path.join(root, f"new-in-{me}"), leis)
        oks = [team_ok(teams, t) for t in sorted(teams or {})]
        check(teams and all(x[0] for x in oks), f"new kit ingests the hub as {me}: {[x[1] for x in oks]} {err}")

    # 第 11 节回滚
    rb = "\n".join([f"S=~/agw-share/scripts; U=~/.config/systemd/user; T={T}"] + upg.get(11, []) + ["systemctl --user fire agw-share.timer; echo \"@@FIRE exit $?\""])
    p = sh(rb, "rollback.log")
    m3 = json.load(open(os.path.join(hubshare, team, "v1", "manifest.json")))
    now = {f: open(os.path.join(S, f), "rb").read() for f in os.listdir(S) if os.path.isfile(os.path.join(S, f))}
    check("@@FIRE exit 0" in p.stdout and now == snap_old and m3.get("rev") == old_rev,
          f"rollback: scripts back to {old} ({'same' if now == snap_old else 'DIFFERENT'}), round after rollback publishes rev {m3.get('rev')}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--build", default=os.path.join(HOME0, "agw-obs-tmp", "peer141"))
    a = ap.parse_args()
    zp = os.path.join(a.build, "out", "peer-share-v1.4.1.zip")
    upg = blocks(zipfile.ZipFile(zp).read("UPGRADE.md").decode("utf-8"))
    print("UPGRADE.md bash blocks per step:", {k: len(v) for k, v in sorted(upg.items())})
    for team, old, rev in TEAMS:
        sim(a.build, team, old, rev, zp, upg)
    print(f"\nsimulate: {'OK' if not FAILS else 'FAILED ' + str(len(FAILS))}")
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
