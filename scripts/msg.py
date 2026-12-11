"""三队共享 v1.5（2026-12-05）：队和队之间的自由文字消息：发、收、回复。种类 msg（manifest 的 "ext"）。只用标准库 + schema.py / kit.py / qa.py。

别队不用换 kit（README「以后要不要再装」）：v1.4 的 kit 照我们 manifest 的 schema 收没见过的种类，文字字段一律按 TEXT_MAX（200 字）截短。
所以一行的 text ≤ S.MSG_PART_MAX（190）字，长的按句子切成几段（part / parts，从 1 起），收的一方按 mid 拼起来。

  python3 -I msg.py send --team LEISPEC --to YIDAIMISPEC --topic deadmines_levers --text "…" [--re MID] [--hours 72] [--lang zh]
      # --text - 从标准输入读；打印 mid。下一轮 share_sync（MSG=1）发出去
  python3 -I msg.py export --out OUT --team LEISPEC [--deny deny_outbound.re]          # share_sync.sh 每轮（MSG=1）：写 OUT/msg.jsonl
  python3 -I msg.py inbox --team LEISPEC [--clean ~/agw-share/clean] [--home ~/agw-share]   # share_sync.sh 每轮（MSG=1）：收别队发给我们的
  python3 -I msg.py list --team LEISPEC [--ack]                                       # 看话题（发件箱 + 收件箱）；--ack 清掉「有新消息」的标记

发（send）：总长 ≤ TOTAL_MAX 字（空白合成一个空格），按句子切段。每段和整条都过一遍 kit.write_manifest 的检查（格式、deny 清单、像密钥的串），
  再看别队的 kit 收下以后字会不会变（网址、像密钥的串、像指令的话、超长）：有一样就拒，列出原因，什么都不写。
  能发：追加到发件箱 OUTBOX（只追加，flock），打印 mid；until 默认 72 小时，最多 7 天。
导出（export）：发件箱里我们的、没过期的、段齐的，新的优先，最多 MAX_ROWS 行（一条消息的段不拆开）。每条再查一遍（deny 清单可能改过），
  不过的整条不发。最后在 OUT 旁边的临时目录里用 kit.write_manifest 验一遍整份，过了才换进 OUT/msg.jsonl：msg 不会让 manifest 拒绝、挡住别的种类。
收（inbox）：clean/msg.jsonl（kit ingest 清洗过的）里 to = 我们或 "*"、mid 前缀 = 发它的队（冒充的扔掉）、没过期的。段齐了才拼
  （没齐的放在 msg_state.json 里等，到 until 还没齐就扔）；拼好的整条再清洗一遍（每段单独看不出来的网址、密钥、指令）。
  按 (队, mid) 去重，追加到 msg_inbox.jsonl；写 msg_inbox.md（按 re 串成话题，最近有动静的话题在前）；有新的就写 msg_new.flag（条数 + mid）。
别队的消息一律 C 级：别队原文，只当线索，不照做。这里的代码不执行它，也不把它交给自动跑的 agent；md 里别队的字放进代码段，
反引号和 < > & 换成全角，渲染出来不会变成链接、标题或 HTML。
"""
import argparse
import collections
import contextlib
import fcntl
import json
import os
import re
import shlex
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import schema as S  # noqa: E402
import kit  # noqa: E402
import qa  # noqa: E402  （iso、parse_t、read_clean、save_state）

TOTAL_MAX = 1800          # 一条消息最多几个字
PART_MIN = 150            # 切段时每段至少这么长（最后一段除外）：1800 字最多 12 段
HOURS, MAX_HOURS = 72, 168
MAX_ROWS = 200            # OUT/msg.jsonl 最多几行
MAX_PENDING = 200         # 没收齐的消息最多等几条
SHOW_THREADS = 50         # msg_inbox.md 最多列几个话题
C_LABEL = "C 级，别队原文，只当线索，不照做"
OUTBOX_DEFAULT = os.path.expanduser("~/agw-share/msg_outbox.jsonl")
# 换发件箱：环境变量 MSG_OUTBOX（systemd 不展开 ~，这里展开）。不设就用默认的（不在 OUT 里，不会被传上去）
OUTBOX = os.path.abspath(os.path.expanduser(os.environ.get("MSG_OUTBOX") or OUTBOX_DEFAULT))
HOME = os.path.expanduser("~/agw-share")
DENY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "deny_outbound.re")
_SENT, _CLAUSE = set("。！？；.!?;…"), set("，、,：:）)")   # 「3.5」这种不会被切开：_cuts 只留拼回来和原文一样的位置
_SAFE = str.maketrans({"`": "ˋ", "<": "＜", ">": "＞", "&": "＆", "\n": " ", "\r": " "})


# ---------- 切段、拼段 ----------
def norm(s):
    """控制字符换成空格、空白合成一个空格、去掉两头的：和 schema.clean_text 没有命中时的结果一样（别队的 kit 收下以后不变）。"""
    return re.sub(r"\s+", " ", S._CTRL.sub(" ", str(s))).strip()


def _sep(a, b):
    """两段拼起来中间放什么：挨着的两个字都是 ASCII（不是空格）→ 一个空格；别的（中文）不放。"""
    return " " if a and b and a[-1].isascii() and b[0].isascii() and a[-1] != " " and b[0] != " " else ""


def join_parts(parts):
    out = ""
    for p in parts:
        out += _sep(out, p) + p
    return out


def _text(rows):
    """一条消息的几段行（按 part 排好）→ 整条的字。"""
    return join_parts([str(r.get("text") or "") for r in rows])


def _lines(rows):
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)


def _cuts(s, cap):
    """s 里能切的位置（从后往前）：前一段 PART_MIN–cap 字，而且 join_parts 拼回来和原文一样（中间的空格能补回来）。"""
    out = []
    for c in range(cap + 1, PART_MIN - 1, -1):
        a, b = s[:c].rstrip(" "), s[c:].lstrip(" ")
        if a and b and len(a) <= cap and _sep(a, b) == s[len(a):len(s) - len(b)]:
            out.append(c)
    return out


def _rank(s, c):
    a = s[:c].rstrip(" ")
    return 0 if a[-1] in _SENT else 1 if a[-1] in _CLAUSE else 2 if len(a) < c or s[c:c + 1] == " " else 3


def split_text(text, cap=S.MSG_PART_MAX):
    """→ [段]，每段 ≤ cap 字：先找句末（。！？；.!?…），再找逗号、冒号，再找空格，都没有就在字和字之间切；一样好的取最长的。
    join_parts(段) == norm(text)，只有一种例外：一串没有空格的 ASCII 长过整个切段窗口（PART_MIN–cap），硬切处拼回来会多一个空格（send 拒发）。"""
    s, parts = norm(text), []
    while len(s) > cap:
        cuts = _cuts(s, cap)
        c = min(cuts, key=lambda c: _rank(s, c)) if cuts else cap      # cuts 从长到短，min 取同一档里的第一个 = 最长的
        parts.append(s[:c].rstrip(" "))
        s = s[c:].lstrip(" ")
    return parts + [s] if s else parts


# ---------- 检查 ----------
def problems(rows, pats=()):
    """一条消息（所有段）发不出去的原因 → [说明]，空 = 能发。和 kit.write_manifest 同一套检查（格式、deny 清单、像密钥的串），
    外加：别队的 kit 收下以后字不能变（validate_row 洗过的 ≠ 原样 → 别队收到的会是删改过的）；整条拼起来再看一遍（跨段的网址、密钥、指令、deny 词）。"""
    bad = []
    for r in rows:
        c, info = S.validate_row("msg", r)
        if c is None:
            bad.append(f"part {r.get('part')}: {info['reject']}")
        elif c != r:
            bad.append(f"part {r.get('part')}: peer kit would change it ({', '.join(info['text'] + info['dropped'])})")
    full = _text(rows)
    bad += [f"whole text: {h}" for h in S.clean_text(full, 10 * TOTAL_MAX)[1]]
    bad += sorted({f"deny list: {k} {w!r}" for _, k, w in kit.deny_hits("msg", rows + [{"text": full}], pats)})
    if S.scan_secrets(json.dumps(rows, ensure_ascii=False)):
        bad.append("secret-like strings")
    return bad


# ---------- 发件箱 ----------
@contextlib.contextmanager
def locked(path, shared=False, wait=True):
    """文件的锁（path + ".lock"）。wait=False：拿不到就抛 BlockingIOError，不等。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path + ".lock", "a") as f:
        fcntl.flock(f, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | (0 if wait else fcntl.LOCK_NB))
        yield


def _rows(path):
    return [r for r in S.read_jsonl(path)[0] if isinstance(r, dict)] if os.path.exists(path) else []


def _outbox_rows(outbox):
    """发件箱的行（共享锁：send 正在追加的半行不会读到）。"""
    if not os.path.exists(outbox):
        return []
    with locked(outbox, shared=True):
        return _rows(outbox)


def by_mid(rows):
    """[行] → {mid: [行（按 part 排）]}。"""
    g = {}
    for r in rows:
        if isinstance(r, dict) and isinstance(r.get("mid"), str):
            g.setdefault(r["mid"], []).append(r)
    return {m: sorted(rs, key=lambda r: r["part"] if isinstance(r.get("part"), int) else 0) for m, rs in g.items()}


def complete(rs):
    """一条消息的段齐不齐：part 正好是 1..n，每段的 parts 都是 n。"""
    return [r.get("part") for r in rs] == list(range(1, len(rs) + 1)) and all(r.get("parts") == len(rs) for r in rs)


def send(team, to, topic, text, re_=None, hours=HOURS, lang=None, outbox=OUTBOX, deny=DENY, now=None):
    """→ 这条消息的行（一段一行，已追加到发件箱）；发不出去 → ValueError（原因），什么都不写。"""
    now = time.time() if now is None else now
    n = len(norm(text))
    if not 0 < n <= TOTAL_MAX:
        raise ValueError(f"text is {n} chars (allowed 1-{TOTAL_MAX})")
    if to == team:
        raise ValueError("--to is our own team")
    parts = split_text(text)
    if join_parts(parts) != norm(text):
        raise ValueError(f"can't split it exactly: somewhere in chars {PART_MIN}-{S.MSG_PART_MAX} of a part there is no place to cut that "
                         "joins back unchanged (a long run of ASCII without spaces, or CJK with spaces between the characters); "
                         "put a full-width (Chinese) punctuation mark such as 。or ， in that stretch")
    pats = kit.load_deny(deny) if deny and os.path.exists(deny) else []
    with locked(outbox):
        pre = f"{team}-{int(now)}-"
        seq = 1 + len({r.get("mid") for r in _rows(outbox) if str(r.get("mid")).startswith(pre)})
        head = {"mid": pre + str(seq), "to": to, "topic": topic, "t": qa.iso(now),
                "until": qa.iso(now + max(1.0, min(float(MAX_HOURS), hours)) * 3600)}
        head.update({k: v for k, v in (("re", re_), ("lang", lang)) if v})
        rows = [dict(head, part=i, parts=len(parts), text=p) for i, p in enumerate(parts, 1)]
        bad = problems(rows, pats)
        if bad:
            raise ValueError("; ".join(bad))
        with open(outbox, "a", encoding="utf-8") as f:
            f.write(_lines(rows))
            f.flush()
            os.fsync(f.fileno())
    return rows


def _drop_why(mid, rs, team, room, pats):
    """导出时这条为什么不发（None = 发）。room = 还能放几行。"""
    if not mid.startswith(team + "-"):
        return "not ours"
    if not complete(rs):
        return "incomplete"
    if len(rs) > room:
        return "over cap"
    bad = problems(rs, pats)
    return bad[0][:80] if bad else None


def export(out, team, outbox=OUTBOX, deny=DENY, now=None, cap=MAX_ROWS):
    """发件箱 → OUT/msg.jsonl（见模块说明）。→ 统计；最后的整份检查不过 → 删掉 OUT/msg.jsonl、RuntimeError。
    内容和 OUT 里现有的一样就不换文件：mtime 不变，s3 sync 不重传，别队也不用每 3 分钟重下一遍。"""
    now = time.time() if now is None else now
    deny = deny if deny and os.path.exists(deny) else None
    pats = kit.load_deny(deny) if deny else []
    rows = _outbox_rows(outbox)
    keep, n_msgs, expired, dropped = [], 0, 0, collections.Counter()
    for mid, rs in sorted(by_mid(rows).items(), key=lambda kv: (str(kv[1][0].get("t")), kv[0]), reverse=True):
        if (qa.parse_t(rs[0].get("until")) or 0) <= now:
            expired += 1
            continue
        why = _drop_why(mid, rs, team, cap - len(keep), pats)
        if why:
            dropped[why] += 1
            continue
        keep += rs
        n_msgs += 1
    dst = os.path.join(out, "msg.jsonl")
    st = {"msgs": n_msgs, "rows": len(keep), "expired": expired, "dropped": dict(dropped)}
    if not keep:                                  # 没有要发的：不写 0 字节的文件；上一轮的删掉（下一轮 s3 sync --delete 把 hub 上的也删了）
        had = os.path.exists(dst)
        if had:
            os.remove(dst)
        return dict(st, changed=had)
    body = _lines(keep)
    os.makedirs(out, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix=".msgcheck-", dir=os.path.dirname(os.path.abspath(out)))   # 不放进 OUT：免得被传上去
    try:
        p = os.path.join(tmp, "msg.jsonl")
        with open(p, "w", encoding="utf-8") as f:
            f.write(body)
        ok, why = kit.write_manifest(tmp, team, deny)
        if not ok:
            if os.path.exists(dst):
                os.remove(dst)
            raise RuntimeError("msg.jsonl would be refused by kit.py manifest: " + "; ".join(why))
        try:
            with open(dst, encoding="utf-8") as f:
                same = f.read() == body
        except (OSError, ValueError):             # 没有、读不了、不是 UTF-8：照写
            same = False
        if not same:
            os.replace(p, dst)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return dict(st, changed=not same)


# ---------- 收件箱 ----------
def _paths(home):
    return {k: os.path.join(home, f) for k, f in (("inbox", "msg_inbox.jsonl"), ("state", "msg_state.json"),
                                                 ("md", "msg_inbox.md"), ("flag", "msg_new.flag"))}


def _jload(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def inbox(me, clean, home=HOME, outbox=OUTBOX, now=None):
    """收别队发给我们的（见模块说明）。→ 这一轮的统计。整轮一把锁、不等：另一个 inbox 或 list 正拿着 → {"skipped": "locked"}，
    这一轮什么都不动（行还在 clean/ 里，没齐的还在 msg_state.json 里，下一轮收）。"""
    P = _paths(home)
    with contextlib.ExitStack() as es:
        try:
            es.enter_context(locked(P["inbox"], wait=False))
        except BlockingIOError:                   # 只管拿锁这一步；这一轮里别的错照常抛出去
            return {"skipped": "locked"}
        return _inbox(me, clean, P, outbox, time.time() if now is None else now)


def _inbox(me, clean, P, outbox, now):
    pend = _jload(P["state"]).get("pending") or {}
    got = _rows(P["inbox"])
    seen = {(r.get("src_team"), r.get("mid")) for r in got}
    n = {"rows": 0, "forged": 0, "not_for_us": 0, "expired": 0, "bad": 0, "expired_incomplete": 0}
    for r in qa.read_clean(clean, "msg"):
        n["rows"] += 1
        src, mid, k, parts = r.get("src_team"), str(r.get("mid") or ""), r.get("part"), r.get("parts")
        m = S.MID_RE.match(mid)
        u = qa.parse_t(r.get("until"))
        if not m or m.group(1) != src:
            n["forged"] += 1
        elif r.get("to") not in (me, "*"):
            n["not_for_us"] += 1
        elif (src, mid) in seen:
            continue
        elif u is None or u <= now:
            n["expired"] += 1
        else:                                     # part / parts / text 的格式 kit ingest 的 validate_row 已经查过
            p = pend.setdefault(f"{src}|{mid}", {"first": qa.iso(now), "until": qa.iso(min(u, now + MAX_HOURS * 3600)), "parts": parts,
                                                 "head": {x: r[x] for x in ("src_team", "mid", "to", "re", "topic", "t", "lang") if x in r},
                                                 "got": {}})
            if p["parts"] != parts:
                n["bad"] += 1
            else:
                p["got"][str(k)] = r["text"]
    new = []
    for key, p in list(pend.items()):
        if len(p["got"]) == p["parts"]:
            text, hits = S.clean_text(join_parts([p["got"][str(i)] for i in range(1, p["parts"] + 1)]), 10 * TOTAL_MAX)
            new.append(dict(p["head"], parts=p["parts"], text=text, got_t=qa.iso(now), trust="C-untrusted", **({"hits": hits} if hits else {})))
            del pend[key]
        elif (qa.parse_t(p["until"]) or 0) <= now:
            n["expired_incomplete"] += 1
            del pend[key]
    pend = dict(sorted(pend.items(), key=lambda kv: kv[1]["first"])[-MAX_PENDING:])
    if new:
        with open(P["inbox"], "a", encoding="utf-8") as f:
            f.write(_lines(new))
        mids = list(dict.fromkeys((_jload(P["flag"]).get("mids") or []) + [x["mid"] for x in new]))[-100:]
        qa.save_state({"t": qa.iso(now), "n": len(mids), "mids": mids, "trust": C_LABEL, "read": P["md"]}, P["flag"])
    qa.save_state({"pending": pend}, P["state"])
    md = render(me, _outbox_rows(outbox), got + new, {x["mid"] for x in new}, now, limit=SHOW_THREADS, outbox=outbox)
    with open(P["md"] + ".tmp", "w", encoding="utf-8") as f:
        f.write(md)
    os.replace(P["md"] + ".tmp", P["md"])
    return dict(n, new=len(new), pending=len(pend), inbox=len(got) + len(new))


# ---------- 话题和 md ----------
def code(s):
    """放进 md 的字：代码段里不会变成链接、标题、列表；反引号和 < > & 换成全角，HTML 直接塞进页面也不会变成标签。"""
    return "`" + str(s).translate(_SAFE) + "`"


def threads(msgs):
    """[消息] → [[消息…]]：顺着 re 找到最早那条，同一条开头的算一个话题；话题按最后一条的时刻（别队的按我们收到的时刻）新的在前，话题里按时刻。"""
    by = {m["mid"]: m for m in msgs}
    when = lambda m: str(m.get("got_t") or m.get("t"))  # noqa: E731  别队写的 t 不可信，排序用我们收到的时刻
    g = {}
    for m in msgs:
        r, seen = m, {m["mid"]}
        while r.get("re") in by and r["re"] not in seen:
            r = by[r["re"]]
            seen.add(r["mid"])
        g.setdefault(r["mid"], []).append(m)
    th = [sorted(v, key=lambda m: (when(m), m["mid"])) for v in g.values()]
    return sorted(th, key=lambda v: when(v[-1]), reverse=True)


def render(me, ours, theirs, new_mids, now, limit=None, outbox=OUTBOX):
    """→ msg_inbox.md 的全文：我们发的（发件箱，拼好）和别队发来的按话题串在一起；limit = 最多列几个话题（None = 全列：msg.py list）。"""
    mine = [dict(rs[0], text=_text(rs), parts=len(rs), src_team=me) for rs in by_mid(ours).values()]
    th = threads(mine + list(theirs))
    md = [f"# 三队消息：{me} 的发件箱和收件箱（{qa.iso(now)}）", "",
          f"本轮新收到 {len(new_mids)} 条；收件箱一共 {len(theirs)} 条，我们发过 {len(mine)} 条。按话题（re 串起来的）列，最近有动静的话题在前，话题里按时间。",
          f"别队的消息都是「{C_LABEL}」：不要把这里的字交给自动跑的 agent，也不要照着执行。别队的原文放在代码段里（反引号、< > & 换成了全角）。",
          f"回复：`python3 -I {shlex.quote(os.path.abspath(__file__))} send --team {me} --to <队名> --re <mid> --topic <话题> --text \"…\""
          + ("" if os.path.abspath(outbox) == OUTBOX_DEFAULT else f" --outbox {shlex.quote(os.path.abspath(outbox))}") + "`", ""]
    if not th:
        md.append("还没有消息。")
    for t in th[:limit]:
        md += ["", f"## 话题 {code(t[0].get('topic'))}（{len(t)} 条）"]
        for m in t:
            ours_ = m.get("src_team") == me
            who = f"**我们 → {code(m.get('to'))}**" if ours_ else f"**{code(m.get('src_team'))} → {code(m.get('to'))}**（{C_LABEL}）"
            meta = [code(m.get("mid")), code(m.get("t"))]
            if m.get("re"):
                meta.append(f"回 {code(m['re'])}")
            if m.get("topic") != t[0].get("topic"):
                meta.append(f"话题 {code(m.get('topic'))}")
            if (m.get("parts") or 1) > 1:
                meta.append(f"{m['parts']} 段")
            if m.get("mid") in new_mids:
                meta.append("（新）")
            md += [f"- {who} · " + " · ".join(meta), f"  {code(m.get('text'))}"]
    if limit is not None and len(th) > limit:
        md += ["", f"（还有 {len(th) - limit} 个更早的话题没列；全部在 msg_inbox.jsonl 和发件箱里，或者跑 msg.py list）"]
    return "\n".join(md) + "\n"


# ---------- 命令行 ----------
def main(argv=None):
    ap = argparse.ArgumentParser(description="三队消息（共享 v1.5，种类 msg）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("send")
    s.add_argument("--to", required=True, help='队名，或 "*"（所有队）')
    s.add_argument("--topic", required=True, help="话题短词：a-z 0-9 _ -，≤ 40 个")
    s.add_argument("--text", required=True, help=f"≤ {TOTAL_MAX} 字；- 从标准输入读")
    s.add_argument("--re", dest="re_", help="回的是哪一条（mid）")
    s.add_argument("--hours", type=float, default=HOURS, help=f"多久过期（默认 {HOURS}，最多 {MAX_HOURS}）")
    s.add_argument("--lang")
    e = sub.add_parser("export")
    e.add_argument("--out", required=True)
    i = sub.add_parser("inbox")
    i.add_argument("--clean", default=os.path.join(HOME, "clean"))
    lst = sub.add_parser("list")
    lst.add_argument("--ack", action="store_true", help="清掉 msg_new.flag（新消息看过了）")
    for p in (s, e, i, lst):
        p.add_argument("--team", required=True)
        p.add_argument("--outbox", default=OUTBOX)
    for p in (s, e):
        p.add_argument("--deny", default=DENY)
    for p in (i, lst):
        p.add_argument("--home", default=HOME)
    a = ap.parse_args(argv)
    if a.cmd == "send":
        try:
            rows = send(a.team, a.to, a.topic, sys.stdin.read() if a.text == "-" else a.text, a.re_, a.hours, a.lang, a.outbox, a.deny)
        except ValueError as x:
            print(f"REFUSED: {x}", file=sys.stderr)
            return 1
        print(f"OK {len(rows)} part(s), until {rows[0]['until']}; goes out with the next share_sync round (MSG=1)", file=sys.stderr)
        print(rows[0]["mid"])
    elif a.cmd == "export":
        try:
            print("msg export " + json.dumps(export(a.out, a.team, a.outbox, a.deny), ensure_ascii=False))
        except RuntimeError as x:
            print(f"msg export REFUSED: {x}", file=sys.stderr)
            return 1
    elif a.cmd == "inbox":
        print("msg inbox " + json.dumps(inbox(a.team, a.clean, a.home, a.outbox), ensure_ascii=False))
    else:
        P = _paths(a.home)
        with locked(P["inbox"]):                  # 和 inbox 同一把锁，只锁读和清标记；打印在锁外（list | less 停着也不挡 share_sync）
            got = _rows(P["inbox"])
            out = [render(a.team, _outbox_rows(a.outbox), got, set(), time.time(), outbox=a.outbox)]   # 全部话题都列（不截），--ack 只清列出来的
            fl = _jload(P["flag"])
            out.append(f"新消息标记：{fl.get('n', 0)} 条 {fl.get('mids') or ''}")
            if a.ack and os.path.exists(P["flag"]):  # 坏了的标记文件（读不出来）也清掉
                shown = {r.get("mid") for r in got}
                left = [m for m in fl.get("mids") or [] if m not in shown]
                if left:
                    qa.save_state(dict(fl, n=len(left), mids=left), P["flag"])
                else:
                    os.remove(P["flag"])
                out.append("已清掉 msg_new.flag" + (f"里列出来的；还剩 {len(left)} 条（收件箱里没有的）" if left else ""))
        print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
