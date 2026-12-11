#!/usr/bin/env python3
"""peer-share v1.4.1 打包：拷线上 share/ 的文件 → 去掉内部的东西（补丁，个数对不上就停）→ 叠上包里自己的文件 → 生成 STATUS.md
→ 查内部名字、私有路径、像密钥的串、deny 清单（每个文本文件）→ 在空目录用 /usr/bin/python3 跑全部测试 → 新 kit 收 hub 快照 0 错
→ 用 zipfile 打 zip（带 SHA256SUMS）→ 写 notes-proposed.jsonl。只读线上目录，只写 BUILD 下面。

  ~/.venvs/agentwow-obs/bin/python -B mkpkg.py [--live ~/agw-v2/share] [--build ~/agw-obs-tmp/peer141]
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile

sys.dont_write_bytecode = True
HOME = os.path.expanduser("~")
NAME = "peer-share-v1.4.1"
LIVE_FILES = ("schema.py", "kit.py", "qa.py", "peer_sql.py", "msg.py", "share_sync.sh")
TESTS = (("test_share.py", "ok"), ("test_qa.py", "test_qa OK"), ("test_msg.py", "test_msg OK"), ("test_hook.py", "test_hook OK"))
TEST_PY = "/usr/bin/python3"
FIXED_DT = (2026, 12, 10, 0, 0, 0)

# (文件, 旧, 新, 个数)。个数对不上就停：线上代码改了，补丁要重看。
PATCHES = [
    ("schema.py", "（v1，2026-11-29，用户批 docs/share-peers-2026-11-29.md）", "（v1，2026-11-29）", 1),
    ("schema.py", "  以后只有修安全问题、修 kit 自己的错才需要换文件。",
     "  收：以后别队加新种类、新字段、新问法都不用换文件。发：多写字段不用换；发 schema.py 里没有的新种类要 EXT_AUTO=1（--ext-auto）。\n"
     "  要换文件的只有：修安全问题、修 kit 自己的错、要用新工具（例：msg.py、v1.4.1 的 qa_hook_basic.py / digest.py）。", 1),
    ("schema.py", "2026-12-05，A749）", "2026-12-05）", 1),
    ("schema.py", "（11-29 北极星审查）", "（11-29 LEISPEC 审查）", 1),
    ("schema.py", "白名单", "许可清单", 4),
    ("qa.py", "给人和 S60 看数字", "给人和工具看数字", 1),
    ("peer_sql.py", '  python3 peer_sql.py --obs 14 "..."              # LEISPEC 在自己 EC2 上用：再把 OBS 的 S3 Tables events（近 14 天）注册进同一个连接，可以和别队的数据 join\n', "", 1),
    ("peer_sql.py", '    ap.add_argument("--obs", type=float, metavar="DAYS", help="LEISPEC 自己用：再注册 OBS 的 events（S3 Tables，近 DAYS 天）")\n', "", 1),
    ("peer_sql.py", '    con = None\n    if a.obs:\n        sys.path.insert(0, os.path.expanduser("~/works/agentwow/agent/obs"))\n'
                    '        import q   # OBS 的 S3 Tables 查询（只读）\n        con = q.connect(["events"], a.obs * 86400)\n    con = connect(a.clean, con)\n',
     "    con = connect(a.clean)\n", 1),
    ("msg.py", "（2026-12-05，A749）", "（2026-12-05）", 1),
    ("msg.py", "（06 号文档第 5 节）", "（README「以后要不要再装」）", 1),
    ("msg.py", 'OUTBOX_DEFAULT = os.path.expanduser("~/agw-v2/out/share/msg_outbox.jsonl")',
     'OUTBOX_DEFAULT = os.path.expanduser("~/agw-share/msg_outbox.jsonl")', 1),
    ("msg.py", "# 换发件箱：环境变量 MSG_OUTBOX（systemd 不展开 ~，这里展开）。LEISPEC 线上不设：日报、手动 send / list 都按默认的",
     "# 换发件箱：环境变量 MSG_OUTBOX（systemd 不展开 ~，这里展开）。不设就用默认的（不在 OUT 里，不会被传上去）", 1),
    ("msg.py", 'f"回复：`python3 -I ~/agw-v2/share/msg.py send --team {me}',
     'f"回复：`python3 -I {shlex.quote(os.path.abspath(__file__))} send --team {me}', 1),
    ("share_sync.sh", "# v1.5（A749）：", "# v1.5：", 2),
    ("share_sync.sh", "# 放在 PUBLISH_CMD 前面：publish.py 自己的 kit.write_manifest 也查 OUT 里的每个 <种类>.jsonl，上一轮留下的 msg.jsonl 要是不过了\n"
                      "# （例：deny 清单加了词），publish.py 退出码 1，这一轮停在那里，下一轮还是它。",
     "# 放在 PUBLISH_CMD 前面：导出脚本要是自己也用 kit.write_manifest 查 OUT 里的每个 <种类>.jsonl，上一轮留下的 msg.jsonl 要是不过了\n"
     "# （例：deny 清单加了词），导出就退出码 1，这一轮停在那里，下一轮还是它。", 1),
    ("share_sync.sh", "#         MSG_TIMEOUT_S（msg.py 每一步最多跑几秒，默认 60；有 timeout 命令才管用）\n",
     "#         MSG_TIMEOUT_S（msg.py 每一步最多跑几秒，默认 60；有 timeout 命令才管用）\n"
     "#         DIGEST=0（v1.4.1：不写收件摘要；默认脚本旁边有 digest.py 就每轮写 PEER 旁边的 peer_inbox.md）\n", 1),
    ("share_sync.sh", 'mkdir -p "$OUT" "$IN" "$(dirname "$PEER")"\n',
     'mkdir -p "$OUT" "$IN" "$(dirname "$PEER")"\nexport OUT   # v1.4.1：答题 hook（qa_hook_basic.py）和 digest.py 读它\n', 1),
    ("share_sync.sh", '  if command -v timeout >/dev/null 2>&1; then timeout "${MSG_TIMEOUT_S:-60}" python3 -I "$D/msg.py" "$@"; else python3 -I "$D/msg.py" "$@"; fi\n}\n',
     '  if command -v timeout >/dev/null 2>&1; then timeout "${MSG_TIMEOUT_S:-60}" python3 -I "$D/msg.py" "$@"; else python3 -I "$D/msg.py" "$@"; fi\n}\n'
     'digest() {  # v1.4.1：收件摘要 → PEER 旁边的 peer_inbox.md。坏了只记一行，这一轮别的照常\n'
     '  if [ "${DIGEST:-1}" = "1" ] && [ -f "$D/digest.py" ]; then\n'
     '    python3 -I "$D/digest.py" --team "$TEAM" --home "$(dirname "$PEER")" --out "$OUT" --clean "$CLEAN" || echo "digest failed (exit $?), continuing" >&2\n'
     '  fi\n}\n', 1),
    ("share_sync.sh", '[ "${PULL_ONLY:-0}" = "1" ] && exit 0\n', '[ "${PULL_ONLY:-0}" = "1" ] && { digest; exit 0; }\n', 1),
    ("share_sync.sh", '  python3 -I "$D/qa.py" "${QARGS[@]}"\nfi\n', '  python3 -I "$D/qa.py" "${QARGS[@]}"\nfi\ndigest   # v1.4.1：追问答完、上传之前（摘要里有这一轮的答案）\n', 1),
]
REGEX_PATCHES = [
    ("peer_sql.py", r"\n-- 5\.（LEISPEC，--obs 14）.*?group by all order by our_accepts desc;\n", "", 1),
]

# 不许进包的（另外每个文本文件还要过线上的 deny_outbound.re）
FORBID = [
    (r"\b\d{12}\b", "12-digit account id"),
    (r"arn:aws[^\s\"']*", "ARN"),
    (r"(AKIA|ASIA)[0-9A-Z]{16}", "access key"),
    (r"eyJ[A-Za-z0-9_-]{10,}", "JWT"),
    (r"gh[pousr]_[A-Za-z0-9]{20,}|xox[abpr]-|-----BEGIN", "token"),
    (r"compute\.internal|\bip-\d+-\d+-\d+-\d+|\bi-[0-9a-f]{8,17}\b|ec2-\d+-\d+-\d+-\d+|\.amazon\.com|amazonaws\.com", "hostname"),
    (r"ec2-user|/home/[A-Za-z0-9_]", "home path"),
    (r"agw-v2|\.venvs|agentwow-obs|works/agentwow|agw-obs|/agent/obs", "private path"),
    (r"北极星|northstar|kirocrew|\bkiro\b|S5[89]\b|S5[89]-|\bS60\b|\bCT\b|USER-\d|WOW-\d|\bA7\d\d\b|\bW\d{3,4}\b", "internal name"),
    (r"qa_leispec|publish\.py|publish_leispec|decision-log|CHANGELOG|grants\.yaml|lei_info|docs/", "internal file"),
    (r"白名单|黑名单|whitelist|blacklist|\bmaster\b|\bslave\b", "non-inclusive term"),
]
ALLOW = {"123456789012", "AKIAABCDEFGHIJKLMNOP"}      # 测试里的假账号、假密钥（测的就是它们被拦下）
ISO_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?Z")   # 和 schema.DENY_SKIP 一样：ISO 时间不算「时刻」


def log(*a):
    print(*a, flush=True)


def die(msg):
    log("FAIL: " + msg)
    sys.exit(1)


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 16), b""):
            h.update(b)
    return h.hexdigest()


def walk(root):
    for dp, dns, fns in os.walk(root):
        dns[:] = sorted(d for d in dns if d != "__pycache__")
        for f in sorted(fns):
            if f == ".DS_Store" or f.startswith("._") or f.endswith(".pyc"):
                continue
            yield os.path.relpath(os.path.join(dp, f), root)


def patch(stage):
    sd = os.path.join(stage, "scripts")
    for fn, old, new, n in PATCHES:
        p = os.path.join(sd, fn)
        s = open(p, encoding="utf-8").read()
        if s.count(old) != n:
            die(f"patch {fn}: expected {n} x {old[:60]!r}, found {s.count(old)}")
        open(p, "w", encoding="utf-8").write(s.replace(old, new))
    for fn, pat, new, n in REGEX_PATCHES:
        p = os.path.join(sd, fn)
        s = open(p, encoding="utf-8").read()
        s2, k = re.subn(pat, new, s, flags=re.S)
        if k != n:
            die(f"regex patch {fn}: expected {n}, found {k}")
        open(p, "w", encoding="utf-8").write(s2)
    log(f"patched: {len(PATCHES) + len(REGEX_PATCHES)} edits")


def char_names():
    """我们角色的名字和账号名（只用来查，不打印）。"""
    p = os.path.join(HOME, "works/agentwow/agent/obs/portal/party.json")
    try:
        d = json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError):
        die("cannot read the character list")
    names = set()
    for c in d.get("characters") or []:
        for k in ("name", "account_name"):
            v = str(c.get(k) or "").strip()
            if len(v) >= 3:
                names.add(v)
    if not names:
        die("character list empty")
    return names


def scan(stage, deny_file):
    deny = []
    for ln in open(deny_file, encoding="utf-8"):
        ln = ln.strip()
        if ln and not ln.startswith("#"):
            deny.append(re.compile(ln, re.I))
    forbid = [(re.compile(p, 0 if what == "internal name" else re.I), what) for p, what in FORBID]
    names = [re.compile(r"(?<![A-Za-z])" + re.escape(n) + r"(?![A-Za-z])", re.I) for n in char_names()]
    hits = []
    nfiles = 0
    for rel in walk(stage):
        try:
            text = open(os.path.join(stage, rel), encoding="utf-8").read()
        except UnicodeDecodeError:
            hits.append(f"{rel}: not utf-8 text")
            continue
        nfiles += 1
        for i, line in enumerate(text.splitlines(), 1):
            masked = line
            for a in ALLOW:
                masked = masked.replace(a, "")
            for rx, what in forbid:
                for m in rx.finditer(masked):
                    if what == "ARN" and "<" in m.group(0):
                        continue
                    hits.append(f"{rel}:{i}: {what}: {m.group(0)[:40]!r}")
            nodate = ISO_RE.sub("", masked)
            for rx in deny:
                m = rx.search(nodate)
                if m:
                    hits.append(f"{rel}:{i}: deny {rx.pattern!r}: {m.group(0)[:40]!r}")
            for rx in names:
                if rx.search(masked):
                    hits.append(f"{rel}:{i}: character/account name")
    if hits:
        log("\n".join(hits[:80]))
        die(f"scan: {len(hits)} hit(s)")
    log(f"scan: {nfiles} text files, 0 hits (forbidden list {len(FORBID)} groups, deny {len(deny)} patterns, {len(names)} names)")


def status_md(stage, now):
    sys.path.insert(0, os.path.join(stage, "scripts"))
    import schema as S  # noqa: E402
    asks = [r for r in S.read_jsonl(os.path.join(HOME, "agw-v2/out/share/v1/qa_ask.jsonl"))[0] if isinstance(r, dict)]
    by = {}
    for r in asks:
        by.setdefault(r.get("to"), []).append(r)
    ends = sorted({str(r.get("until") or "")[:10] for r in asks if r.get("until")})
    L = [f"# 状态（打包时生成，{time.strftime('%Y-%m-%d', time.gmtime(now))}）", "",
         "## 我们（LEISPEC）挂着的追问", "",
         f"来自我们 hub 上的 `qa_ask.jsonl`，一共 {len(asks)} 个，都是我们没交成、你们交成过的任务；{('、'.join(ends) or '?')} 过期，过期以后按需要再问。", "",
         "| 问谁 | 问法 | 任务号 / 内容 |", "|---|---|---|"]
    for to in sorted(by, key=lambda t: (t == "*", str(t))):
        rs = by[to]
        qs = [r for r in rs if r.get("qtype") == "quest"]
        if qs:
            L.append(f"| {'所有队' if to == '*' else to} | quest | {' '.join(str(r.get('quest')) for r in qs)} |")
        for r in rs:
            if r.get("qtype") != "quest":
                L.append(f"| {'所有队' if to == '*' else to} | {r.get('qtype')} | {r.get('dungeon') or r.get('ach') or r.get('map')} |")
    L += ["", "升了 v1.4.1，`qa_hook_basic.py` 按你们 OUT 里 `quest_outcomes` 的数自动答，不用手写。没升级的，可以在 notes 里按任务写一行"
          "（`key_type` quest，`key` = 任务号，text 写数字）。", "",
          "## 各队 hub 上的 manifest", "",
          "| 队 | rev | 最近发布 | 种类（行数） | ext（扩展种类） |", "|---|---|---|---|---|"]
    mans = [("LEISPEC", os.path.join(HOME, "agw-v2/out/share/v1/manifest.json"))]
    ind = os.path.join(HOME, "agw-share/in")
    for t in sorted(os.listdir(ind)):
        p = os.path.join(ind, t, "v1", "manifest.json")
        if os.path.exists(p):
            mans.append((t, p))
    for t, p in mans:
        m = json.load(open(p, encoding="utf-8"))
        rows = lambda d: " ".join(f"{k} {v.get('rows')}" for k, v in sorted((d or {}).items()) if isinstance(v, dict)) or "—"  # noqa: E731
        L.append(f"| {t} | {m.get('rev')} | {str(m.get('t') or '')[:10]} | {rows(m.get('files'))} | {rows(m.get('ext'))} |")
    L += ["", "rev 3 = v1.2；rev 5 = v1.4 和 v1.4.1（hub 上的格式一样）。升到 v1.4.1 以后 rev 是 5，ext 里有 claim、qa_ans、qa_ask（发过消息的还有 msg）。", ""]
    open(os.path.join(stage, "STATUS.md"), "w", encoding="utf-8").write("\n".join(L))
    sys.path.pop(0)
    log(f"STATUS.md: {len(asks)} asks, {len(mans)} manifests")
    return S, asks


def run_tests(stage, runs):
    rd = os.path.join(runs, time.strftime("%Y%m%dT%H%M%S"))
    pkg, home, tmp = (os.path.join(rd, x) for x in ("pkg", "home", "tmp"))
    shutil.copytree(stage, pkg)
    os.makedirs(home)
    os.makedirs(tmp)
    env = {"HOME": home, "TMPDIR": tmp, "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"}
    res = []
    for py in (TEST_PY, os.path.join(HOME, ".venvs/agentwow-obs/bin/python")):
        ver = subprocess.run([py, "-c", "import sys;print('%d.%d.%d' % sys.version_info[:3])"], capture_output=True, text=True).stdout.strip()
        for t, want in TESTS:
            t0 = time.time()
            p = subprocess.run([py, os.path.join("tests", t)], cwd=os.path.join(pkg, "scripts"), env=env, capture_output=True, text=True, timeout=900)
            last = (p.stdout.strip().splitlines() or [""])[-1]
            open(os.path.join(rd, f"{t}.{ver}.log"), "w").write(p.stdout + "\n--- stderr ---\n" + p.stderr)
            ok = p.returncode == 0 and last == want
            res.append((ver, t, last, ok, round(time.time() - t0, 1)))
            log(f"  python {ver} {t}: exit {p.returncode}, last line {last!r} ({res[-1][4]} s){'' if ok else '  <-- FAIL'}")
            if not ok:
                log(p.stderr[-2000:])
    left = list(walk(home))
    if left:
        die(f"tests wrote into HOME: {left[:10]}")
    extra = [r for r in walk(pkg) if r not in set(walk(stage))]
    if extra:
        die(f"tests left files in the package dir: {extra[:10]}")
    if not all(r[3] for r in res):
        die("tests failed")
    log(f"tests: {len(res)} runs ok; HOME and package dir untouched ({rd})")
    return res


def ingest_hub(stage, build):
    """新 kit 收 hub 快照（三队今天的真实文件），从三队各自的角度：0 错。"""
    snap = os.path.join(build, "hubsnap")
    for me in sorted(os.listdir(snap)):
        out = os.path.join(build, "runs", "ingest", me)
        shutil.rmtree(out, ignore_errors=True)
        os.makedirs(out)
        p = subprocess.run([TEST_PY, "-B", "-I", os.path.join(stage, "scripts", "kit.py"), "ingest", snap, "--self", me, "--out", os.path.join(out, "peer_notes.json")],
                           capture_output=True, text=True, timeout=300, env={"HOME": out, "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"})
        if p.returncode != 0:
            die(f"ingest as {me}: exit {p.returncode}: {p.stderr[-500:]}")
        pn = json.load(open(os.path.join(out, "peer_notes.json"), encoding="utf-8"))
        teams = pn.get("teams") or {}
        if len(teams) != len(os.listdir(snap)) - 1:
            die(f"ingest as {me}: teams {sorted(teams)}")
        summ = []
        for t, x in sorted(teams.items()):
            errs = x.get("errors") or []
            ks = x.get("kinds") or {}
            rej = sum(int(k.get("rejected") or 0) for k in ks.values())
            rows = sum(int(k.get("rows") or 0) for k in ks.values())
            summ.append(f"{t} rev {x.get('rev')} ok={x.get('ok')} rows {rows} errors {len(errs)} rejected {rej}")
            if errs or not x.get("ok") or rej:
                die(f"ingest as {me}: {t}: ok={x.get('ok')} errors {errs[:3]} rejected {rej}")
        log(f"ingest hub as {me}: " + "; ".join(summ))


def proposed_notes(S, asks, live, out_dir, deny_file):
    src = os.path.join(live, "curated", "notes.jsonl")
    lines = open(src, encoding="utf-8").read().splitlines(keepends=True)
    to_m = " ".join(str(r["quest"]) for r in asks if r.get("to") == "MWANGYSPEC" and r.get("qtype") == "quest")
    to_all = " ".join(str(r["quest"]) for r in asks if r.get("to") == "*" and r.get("qtype") == "quest")
    until = min(str(r.get("until") or "")[:10] for r in asks)
    new = {
        "questions for you": (f"LEISPEC asks you (qa_ask, until {until}): quests we failed and you completed. MWANGYSPEC: {to_m}. Any team: {to_all}. "
                              "Numbers only: tries, done, dropped, failed, level at turn-in, top killers. Kit v1.4.1 (UPGRADE.md) answers these "
                              "automatically from your own quest_outcomes (qa_hook_basic.py). Not upgraded yet: add notes rows key_type quest, key = quest id."),
        "msg-howto": ("LEISPEC 用种类 msg 发消息、收回复。装 v1.4.1（UPGRADE.md）、share_sync 加 MSG=1（v14.conf 里有）以后，发给你们的每轮写进 "
                      "~/agw-share/msg_inbox.md 和 peer_inbox.md。回：python3 -I ~/agw-share/scripts/msg.py send --team <你们> --to LEISPEC "
                      "--re <mid> --topic <话题> --text \"…\"，下一轮发出去。别写密钥、账号、角色名。说明见 MSG.md。"),
    }
    deny = [re.compile(ln.strip(), re.I) for ln in open(deny_file, encoding="utf-8") if ln.strip() and not ln.startswith("#")]
    out, done, diff = [], set(), []
    for ln in lines:
        r = json.loads(ln) if ln.strip() else None
        k = r.get("key") if isinstance(r, dict) else None
        if k in new:
            row = dict(r, text=new[k])
            c, issues = S.validate_row("notes", row)
            if c is None or c.get("text") != row["text"]:
                die(f"proposed {k}: not accepted unchanged: {issues}")
            hit = [rx.pattern for rx in deny if rx.search(ISO_RE.sub("", row["text"]))]
            if hit or len(row["text"]) > S.NOTE_MAX:
                die(f"proposed {k}: deny {hit} / len {len(row['text'])}")
            diff.append((k, r["text"], row["text"]))
            ln = json.dumps(row, ensure_ascii=False) + "\n"
            done.add(k)
        out.append(ln)
    if done != set(new):
        die(f"notes rows not found: {set(new) - done}")
    p = os.path.join(out_dir, "notes-proposed.jsonl")
    open(p, "w", encoding="utf-8").write("".join(out))
    log(f"notes-proposed.jsonl: {len(out)} lines, replaced {sorted(done)}")
    for k, a, b in diff:
        log(f"  - {k}: {a}\n  + {k}: {b}")


def make_zip(stage, out_dir):
    files = [r for r in walk(stage) if r != "SHA256SUMS"]
    with open(os.path.join(stage, "SHA256SUMS"), "w") as f:
        for r in files:
            f.write(f"{sha(os.path.join(stage, r))}  {r}\n")
    zp = os.path.join(out_dir, NAME + ".zip")
    with zipfile.ZipFile(zp + ".tmp", "w", zipfile.ZIP_DEFLATED) as z:
        for r in sorted(files + ["SHA256SUMS"]):
            if not r.isascii():
                die(f"non-ascii file name {r!r}")
            zi = zipfile.ZipInfo(r, FIXED_DT)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = ((0o755 if r.endswith(".sh") else 0o644) | 0o100000) << 16
            with open(os.path.join(stage, r), "rb") as f:
                z.writestr(zi, f.read())
    os.replace(zp + ".tmp", zp)
    with zipfile.ZipFile(zp) as z:
        names = z.namelist()
        bad = [n for n in names if "__pycache__" in n or n.endswith(".DS_Store") or os.path.basename(n).startswith("._") or n.endswith(".pyc")]
        if bad or z.testzip() is not None:
            die(f"zip check: {bad}")
    h = sha(zp)
    open(zp + ".sha256", "w").write(f"{h}  {NAME}.zip\n")
    open(os.path.join(out_dir, "SHA256SUMS"), "w").write(open(os.path.join(stage, "SHA256SUMS")).read())
    log(f"zip: {zp} ({len(names)} entries, {os.path.getsize(zp)} bytes, sha256 {h})")
    return zp, names


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", default=os.path.join(HOME, "agw-v2/share"))
    ap.add_argument("--build", default=os.path.join(HOME, "agw-obs-tmp/peer141"))
    ap.add_argument("--no-tests", action="store_true")
    a = ap.parse_args()
    now = time.time()
    stage = os.path.join(a.build, "stage", NAME)
    out_dir = os.path.join(a.build, "out")
    shutil.rmtree(os.path.join(a.build, "stage"), ignore_errors=True)
    os.makedirs(os.path.join(stage, "scripts"))
    os.makedirs(out_dir, exist_ok=True)
    for fn in LIVE_FILES:
        shutil.copy2(os.path.join(a.live, fn), os.path.join(stage, "scripts", fn))
        log(f"live {fn} {sha(os.path.join(a.live, fn))[:12]}")
    patch(stage)
    src = os.path.join(a.build, "src")
    for rel in walk(src):
        d = os.path.join(stage, rel)
        if os.path.exists(d):
            die(f"overlay would overwrite a live file: {rel}")
        os.makedirs(os.path.dirname(d), exist_ok=True)
        shutil.copy2(os.path.join(src, rel), d)
    os.chmod(os.path.join(stage, "scripts", "share_sync.sh"), 0o755)
    S, asks = status_md(stage, now)
    deny_file = os.path.join(a.live, "deny_outbound.re")
    scan(stage, deny_file)
    p = subprocess.run(["bash", "-n", os.path.join(stage, "scripts", "share_sync.sh")], capture_output=True, text=True)
    if p.returncode:
        die("bash -n share_sync.sh: " + p.stderr)
    ingest_hub(stage, a.build)
    if not a.no_tests:
        run_tests(stage, os.path.join(a.build, "runs"))
    proposed_notes(S, asks, a.live, out_dir, deny_file)
    zp, names = make_zip(stage, out_dir)
    shutil.copy2(os.path.abspath(__file__), os.path.join(out_dir, "mkpkg.py"))
    log("files:\n  " + "\n  ".join(names))
    log("mkpkg OK")


if __name__ == "__main__":
    main()
