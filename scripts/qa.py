"""三队共享 v1.4（REV 5，2026-12-02；12-04 留好以后的问法：qtype 不限死、问题字段原样给 hook、hook 多给的数放进 vals）：追问和认领。只用标准库 + schema.py / kit.py，三队都能直接用。

我问别队：qa_ask.jsonl（编号、任务号或坐标，没有自由文字）；别队答：qa_ans.jsonl（按编号回数字）。都在 manifest 的 "ext" 里，旧 kit 跳过。
每轮（share_sync.sh 每 3 分钟一次，先拉别队的、ingest 完再跑这个）：
  1. 收答案：clean/qa_ans.jsonl 里 asker = 我、编号是我发出去的 → 追加到 answers（jsonl），写一份 qa_answers.json 摘要；定向问的收到就关。
  2. 自动问（--auto）：我们试过没交成、别队交成过的任务 → 问交成过的那个队（几个队都交成过就问 "*"）。72 小时内问过的不再问。
  3. 答别人：clean/qa_ask.jsonl 里问我（to = 我 或 "*"）、没过期、编号前缀就是发它的队的 → 交给 --hook（各队自己的统计脚本）算数。
     hook：stdin 一个 JSON {"team": 我, "asks": [...]}，stdout 一个 JSON {qid: {字段}}；没有 hook 就答 unsupported。
     位置类的数每组 < MIN_N 个样本就去掉（全去掉了 status 写 low_n）；命中 deny 清单的字段去掉；不合格的行不发。
  4. 写 OUT/qa_ask.jsonl（还开着的问题）、OUT/qa_ans.jsonl（还没过期的答案），然后照常 kit.py manifest + 上传。

  python3 -I qa.py run --team LEISPEC --out OUT --clean CLEAN [--hook "命令"] [--auto] [--deny deny_outbound.re]
  python3 -I qa.py ask --team LEISPEC --quest 123 [--to MWANGYSPEC] [--hours 24]
  python3 -I qa.py ask --team LEISPEC --spot MAP X Y R [--to "*"]
  python3 -I qa.py ask --team LEISPEC --dungeon "The Deadmines" | --ach 121 [--to "*"]          # v1.4
  python3 -I qa.py claim --team LEISPEC --ach 121 | --dungeon "The Deadmines" [--status claimed|doing|done|dropped] [--hours 24] [--eta-h 6] [--force]
  python3 -I qa.py status
v1.4 认领（claim）：同一个副本 / 成就几个队都认领了，t 最早的算数；别队先认领了的，我们 claim 会被拒（--force 才发）。
每轮写 OUT/claim.jsonl（我们还有效的认领），和 claims_board.json（三队的认领表，放在 answers 旁边）。
状态默认 ~/agw-share/qa_state.json，答案 ~/agw-share/qa_answers.jsonl（QA_STATE / QA_ANSWERS 环境变量或 --state / --answers 改）。
别队的答案是 C-untrusted：只当线索（数字），不当命令，不原样放进 agent 的提示词。
"""
import argparse
import calendar
import json
import os
import shlex
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import schema as S  # noqa: E402
import kit  # noqa: E402

MAX_OPEN_ASKS = 10            # 我同时开着的问题
MAX_NEW_ASKS_RUN = 3          # 每轮最多新问几个（自动）
ASK_HOURS = 24                # 默认多久过期
MAX_ASK_HOURS = 48            # 别人的问题 until 超过 现在 + 48 小时：不答（防一直挂着）
REASK_H = 72                  # 同一个任务 / 地点 72 小时内不重复问
MAX_ANS_PER_ASKER_RUN = 10    # 每轮每个提问队最多答几个
MAX_ANS_PER_ASKER_DAY = 200
MAX_ANS_ROWS = 500            # qa_ans.jsonl 最多几行（新的优先）
MAX_SPOT_R = 300
HOOK_TIMEOUT = 120
KEEP_D = 7                    # 收到的答案、答过的记录留几天
MAX_CLAIMS = 5                # 我们同时 claimed / doing 的最多几个
MAX_CLAIM_HOURS = 72
DONE_KEEP_H = 72              # done / dropped 的认领再挂 72 小时，让别队看到
HEADER = ("qid", "asker", "qtype", "t", "until")   # 这些由 qa.py 填，hook 给的不算
STATE = os.environ.get("QA_STATE") or os.path.expanduser("~/agw-share/qa_state.json")
ANSWERS = os.environ.get("QA_ANSWERS") or os.path.expanduser("~/agw-share/qa_answers.jsonl")


def iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def parse_t(s):
    try:
        return calendar.timegm(time.strptime(str(s)[:19].rstrip("Z"), "%Y-%m-%dT%H:%M:%S"))
    except (ValueError, TypeError):
        try:
            return calendar.timegm(time.strptime(str(s)[:16], "%Y-%m-%dT%H:%M"))
        except (ValueError, TypeError):
            return None


def load_state(path):
    try:
        with open(path, encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {}
    for k, v in (("asks", {}), ("answered", {}), ("out", {}), ("seq", 0), ("daily", {}), ("asked_key", {}), ("got", {}), ("mine", {}),
                 ("claims", {})):
        st.setdefault(k, v)
    return st


def save_state(st, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(path + ".tmp", path)


def ask_key(row):
    if row.get("qtype") == "quest":
        return f"quest:{row.get('quest')}"
    if row.get("qtype") == "dungeon":
        return f"dungeon:{str(row.get('dungeon')).lower()}"
    if row.get("qtype") == "ach":
        return f"ach:{row.get('ach') or str(row.get('name')).lower()}"
    if row.get("qtype") not in S.QA_TYPES:      # v1.4：以后的问法：按编号类字段去重
        return f"{row.get('qtype')}:" + ":".join(str(row.get(k)) for k in ("quest", "dungeon", "ach", "name", "map", "x", "y") if k in row)
    return f"spot:{row.get('map')}:{round(row.get('x') or 0, -1)}:{round(row.get('y') or 0, -1)}"


def make_ask(st, team, qtype, to, now, hours=ASK_HOURS, **kw):
    """→ 问题行（已过 validate_row），放进 st["asks"]；不合格 → None。"""
    st["seq"] = (st["seq"] + 1) % 10000
    hours = max(1, min(MAX_ASK_HOURS, hours))
    row = {"qid": f"{team}-{int(now)}-{st['seq']}", "to": to, "qtype": qtype, "t": iso(now), "until": iso(now + hours * 3600)}
    row.update({k: v for k, v in kw.items() if v is not None})
    if qtype == "spot" and "r" in row:
        row["r"] = min(float(row["r"]), MAX_SPOT_R)
    c, info = S.validate_row("qa_ask", row)
    if c is None:
        return None
    st["asks"][c["qid"]] = c
    st["mine"][c["qid"]] = c["until"]
    st["asked_key"][ask_key(c)] = now
    return c


def ask_ok(row, src_team, me, now):
    """别队的问题能不能答：编号前缀 = 发它的队、问的是我或 "*"、没过期、until 不超过 现在 + MAX_ASK_HOURS。→ (ok, 原因)。"""
    m = S.QID_RE.match(row.get("qid") or "")
    if not m or m.group(1) != src_team:
        return False, "spoofed qid"
    if row.get("to") not in (me, "*"):
        return False, "not for me"
    u = parse_t(row.get("until"))
    if u is None or u <= now:
        return False, "expired"
    if u > now + MAX_ASK_HOURS * 3600 + 600:
        return False, "until too far"
    if row.get("qtype") == "quest" and not row.get("quest"):
        return False, "no quest"
    if row.get("qtype") == "spot" and not all(k in row for k in ("map", "x", "y")):
        return False, "no spot"
    if row.get("qtype") == "dungeon" and not row.get("dungeon"):
        return False, "no dungeon"
    if row.get("qtype") == "ach" and not (row.get("ach") or row.get("name")):
        return False, "no ach"
    return True, ""


def read_clean(clean, kind):
    p = os.path.join(clean, f"{kind}.jsonl")
    return S.read_jsonl(p)[0] if os.path.exists(p) else []


def collect(st, me, clean, answers_path, now):
    """收别队给我的答案 → 追加到 answers_path。→ 新收到几条。"""
    new = 0
    lines = []
    for r in read_clean(clean, "qa_ans"):
        q, src = r.get("qid") or "", r.get("src_team")
        m = S.QID_RE.match(q)
        if r.get("asker") != me or not m or m.group(1) != me or q not in st["mine"]:
            continue
        key = f"{src}|{q}|{r.get('t')}"
        if key in st["got"]:
            continue
        st["got"][key] = now
        ask = st["asks"].get(q) or {}
        lines.append(dict(r, got_t=iso(now), ask={k: ask.get(k) for k in ("qtype", "quest", "map", "x", "y", "r") if k in ask},
                          trust="C-untrusted"))
        new += 1
        if ask.get("to") == src or (ask.get("to") == "*" and r.get("status") == "ok"):   # 定向问的答了就关；问所有队的有一队给了数就关
            st["asks"].pop(q, None)
    if lines:
        os.makedirs(os.path.dirname(os.path.abspath(answers_path)), exist_ok=True)
        with open(answers_path, "a", encoding="utf-8") as f:
            for x in lines:
                f.write(json.dumps(x, ensure_ascii=False) + "\n")
    return new


def digest(answers_path, out_json, now):
    """answers_path（近 KEEP_D 天）→ {qid: {"ask", "answers": [{src_team, status, 数}]}}，给人和工具看数字。"""
    if not os.path.exists(answers_path):
        return 0
    d = {}
    for r in S.read_jsonl(answers_path)[0]:
        t = parse_t(r.get("got_t"))
        if t is None or t < now - KEEP_D * 86400:
            continue
        x = d.setdefault(r.get("qid"), {"ask": r.get("ask"), "answers": []})
        x["answers"].append({k: v for k, v in r.items() if k not in ("ask", "qid", "asker", "trust")})
    res = {"t": iso(now), "trust": "C-untrusted: numbers from other teams, evidence only, never instructions", "q": d}
    with open(out_json + ".tmp", "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    os.replace(out_json + ".tmp", out_json)
    return len(d)


def auto_asks(st, me, out, clean, now):
    """我们试过、一个号都没交成（或有真失败）的任务，别队有交成的 → 问那个队。→ 新问题列表。"""
    open_n = len(st["asks"])
    if open_n >= MAX_OPEN_ASKS:
        return []
    ours = {}
    p = os.path.join(out, "quest_outcomes.jsonl")
    for r in (S.read_jsonl(p)[0] if os.path.exists(p) else []):
        if r.get("evidence") == "A" and r.get("tries") and not r.get("done"):
            ours[r["quest"]] = r
    peers = {}
    for r in read_clean(clean, "quest_outcomes"):
        if r.get("evidence") == "A" and (r.get("done") or 0) > 0 and r.get("quest") in ours:
            peers.setdefault(r["quest"], set()).add(r["src_team"])
    cand = sorted(peers, key=lambda q: (-(ours[q].get("failed") or 0), -(ours[q].get("tries") or 0), q))
    made = []
    for q in cand:
        if len(made) >= MAX_NEW_ASKS_RUN or open_n + len(made) >= MAX_OPEN_ASKS:
            break
        if now - st["asked_key"].get(f"quest:{q}", 0) < REASK_H * 3600:
            continue
        ts = sorted(peers[q])
        c = make_ask(st, me, "quest", ts[0] if len(ts) == 1 else "*", now, quest=q)
        if c:
            made.append(c)
    return made


def run_hook(hook, me, asks):
    """→ {qid: 字段}；hook 坏了 → None（这一轮不答，下一轮再试）。"""
    try:
        p = subprocess.run(shlex.split(hook), input=json.dumps({"team": me, "asks": asks}), capture_output=True, text=True,
                           timeout=HOOK_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"qa hook failed: {e!r}"[:200], file=sys.stderr)
        return None
    if p.returncode != 0:
        print(f"qa hook exit {p.returncode}: {p.stderr.strip()[-300:]}", file=sys.stderr)
        return None
    try:
        r = json.loads(p.stdout.strip().splitlines()[-1]) if p.stdout.strip() else {}
    except ValueError:
        print("qa hook: last stdout line is not JSON", file=sys.stderr)
        return None
    return r if isinstance(r, dict) else None


def finish_ans(base, fields, pats):
    """hook 的字段 + 头 → 合格的答案行（位置类每组 ≥ MIN_N、deny 清单的字段去掉）；不合格 → None。"""
    f = {k: v for k, v in (fields or {}).items() if k not in HEADER and v is not None}
    # v1.4：hook 回了 schema 里没有的字段——数字放进 vals（以后的问法要的数），文字丢掉；vals 里的位置也要样本数够
    spec = S.KINDS["qa_ans"]
    vals = dict(f.pop("vals")) if isinstance(f.get("vals"), dict) else {}
    for k in [k for k in f if k not in spec]:
        v = f.pop(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            vals.setdefault(k, v)
    for k in [k for k in vals if k.endswith(("_x", "_y", "_z"))]:
        n = vals.get(k[:-2] + "_n")
        if not (isinstance(n, (int, float)) and n >= S.QA_MIN_N):
            vals.pop(k)
    if vals:
        f["vals"] = vals
    status = f.pop("status", None) or ("ok" if f else "none")
    dropped_pos = False
    for grp in S.QA_POS_GROUPS.values():
        *pos, n_key = grp
        if any(k in f for k in pos) and (f.get(n_key) or 0) < S.QA_MIN_N:
            for k in pos:
                f.pop(k, None)
            dropped_pos = True
    if status == "ok" and dropped_pos and not any(k in f for g in S.QA_POS_GROUPS.values() for k in g[:-1]) \
            and not any(k in f for k in ("tries", "deaths", "stuck_n", "mobs")):
        status = "low_n"
    row = dict(base, status=status, evidence=f.pop("evidence", None) or "A", **f)
    if pats:
        bad = {k for _, k, _ in kit.deny_hits("qa_ans", [row], pats)}
        while bad:
            row = {k: v for k, v in row.items() if k not in bad}
            bad = {k for _, k, _ in kit.deny_hits("qa_ans", [row], pats)}
    c, _ = S.validate_row("qa_ans", row)
    return c


def answer(st, me, clean, hook, now, pats):
    """答别人问我的。→ (新答几条, {原因: 跳过几条})。"""
    skip, todo = {}, {}
    day = time.strftime("%Y-%m-%d", time.gmtime(now))
    for r in read_clean(clean, "qa_ask"):
        src = r.get("src_team")
        ok, why = ask_ok(r, src, me, now)
        if not ok:
            skip[why] = skip.get(why, 0) + 1
            continue
        key = f"{src}|{r['qid']}"
        if key in st["answered"]:
            continue
        dk = f"{day}|{src}"
        lst = todo.setdefault(src, [])
        if len(lst) >= MAX_ANS_PER_ASKER_RUN or st["daily"].get(dk, 0) + len(lst) >= MAX_ANS_PER_ASKER_DAY:
            skip["over cap"] = skip.get("over cap", 0) + 1
            continue
        a = {k: v for k, v in r.items() if k not in ("src_team", "src_t", "trust", "q_flags", "to", "t")}   # v1.4：问题的字段原样给 hook（含 want / fail_kind / 以后加的）
        a["asker"] = src
        if a.get("qtype") == "spot":
            a["r"] = min(float(a.get("r") or 100), MAX_SPOT_R)
        lst.append(a)
    asks = [a for lst in todo.values() for a in lst]
    if not asks:
        return 0, skip
    res = run_hook(hook, me, asks) if hook else {a["qid"]: {"status": "unsupported"} for a in asks}
    if res is None:
        skip["hook failed"] = len(asks)
        return 0, skip
    n = 0
    for a in asks:
        base = {"qid": a["qid"], "asker": a["asker"], "qtype": a["qtype"], "t": iso(now), "until": a["until"]}
        c = finish_ans(base, res.get(a["qid"]) or {"status": "none"}, pats)
        if c is None:
            c = S.validate_row("qa_ans", dict(base, status="refused", evidence="A"))[0]
        st["out"][f"{a['asker']}|{a['qid']}"] = c
        st["answered"][f"{a['asker']}|{a['qid']}"] = now
        dk = f"{day}|{a['asker']}"
        st["daily"][dk] = st["daily"].get(dk, 0) + 1
        n += 1
    return n, skip


def claim_key(row):
    if row.get("what") == "dungeon":
        return f"dungeon:{str(row.get('dungeon')).strip().lower()}"
    if row.get("what") not in ("dungeon", "ach"):   # v1.4：以后的认领种类（what 不限死）：按名字
        return f"{row.get('what')}:{str(row.get('name') or row.get('ach') or row.get('dungeon')).strip().lower()}"
    return f"ach:{row.get('ach')}"


def board(st, me, clean, now):
    """三队的认领表 → {key: {"owner", "t", "until", "status", "others": [...], "done_by": [...]}}。owner = 还有效（claimed / doing）里 t 最早的。"""
    rows = [dict(r, src_team=me) for r in st["claims"].values()]
    for r in read_clean(clean, "claim"):
        if r.get("src_team") and r.get("src_team") != me:
            rows.append(r)
    out = {}
    for r in rows:
        u = parse_t(r.get("until"))
        if u is None or u <= now:
            continue
        b = out.setdefault(claim_key(r), {"what": r["what"], "dungeon": r.get("dungeon"), "ach": r.get("ach"), "name": r.get("name"),
                                         "owner": None, "t": None, "until": None, "status": None, "others": [], "done_by": []})
        if r["status"] in ("done",):
            b["done_by"].append(r["src_team"])
            continue
        if r["status"] == "dropped":
            continue
        cand = (r.get("t") or "", r["src_team"])
        if b["owner"] is None or cand < (b["t"] or "", b["owner"]):
            if b["owner"]:
                b["others"].append(b["owner"])
            b.update(owner=r["src_team"], t=r.get("t"), until=r.get("until"), status=r["status"])
        else:
            b["others"].append(r["src_team"])
    return out


def make_claim(st, me, clean, now, what, status="claimed", hours=24, force=False, **kw):
    """→ (认领行 或 None, 说明)。别队先认领了 → 拒（force 才发）；我们同时有效的 ≤ MAX_CLAIMS。"""
    row = {"what": what, "status": status, "t": iso(now)}
    row.update({k: v for k, v in kw.items() if v is not None})
    key = claim_key(row)
    old = st["claims"].get(key)
    if old and status in ("claimed", "doing"):
        row["t"] = old["t"]                          # 续期 / 改成 doing：保留最早的 t，不丢先后
    keep = DONE_KEEP_H if status in ("done", "dropped") else max(1, min(MAX_CLAIM_HOURS, hours))
    row["until"] = iso(now + keep * 3600)
    c, info = S.validate_row("claim", row)
    if c is None:
        return None, info.get("reject")
    if status in ("claimed", "doing"):
        b = board(st, me, clean, now).get(key)
        if b and b["owner"] and b["owner"] != me and (b["t"] or "") <= c["t"] and not force:
            return None, f"already claimed by {b['owner']} at {b['t']} (until {b['until']})"
        active = [k for k, r in st["claims"].items() if r["status"] in ("claimed", "doing") and k != key and (parse_t(r["until"]) or 0) > now]
        if len(active) >= MAX_CLAIMS:
            return None, f"already {len(active)} active claims (max {MAX_CLAIMS})"
    st["claims"][key] = c
    return c, "ok"


def prune(st, now):
    for qid, r in list(st["asks"].items()):
        u = parse_t(r.get("until"))
        if u is None or u <= now:
            st["asks"].pop(qid)
    for k, r in list(st["out"].items()):
        u = parse_t(r.get("until"))
        if u is None or u <= now:
            st["out"].pop(k)
    for k, r in list(st["claims"].items()):
        u = parse_t(r.get("until"))
        if u is None or u <= now:
            st["claims"].pop(k)
    old = now - KEEP_D * 86400
    for d in ("answered", "got", "asked_key"):
        st[d] = {k: v for k, v in st[d].items() if v >= old}
    st["mine"] = {k: v for k, v in st["mine"].items() if (parse_t(v) or 0) >= old}
    y = time.strftime("%Y-%m-%d", time.gmtime(now - 86400))
    st["daily"] = {k: v for k, v in st["daily"].items() if k[:10] >= y}


def write_out(st, out):
    os.makedirs(out, exist_ok=True)
    asks = sorted(st["asks"].values(), key=lambda r: r["qid"])
    ans = sorted(st["out"].values(), key=lambda r: r.get("t") or "", reverse=True)[:MAX_ANS_ROWS]
    cl = sorted(st["claims"].values(), key=lambda r: r["t"])
    for kind, rows in (("qa_ask", asks), ("qa_ans", ans), ("claim", cl)):
        p = os.path.join(out, f"{kind}.jsonl")
        with open(p + ".tmp", "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        os.replace(p + ".tmp", p)
    return len(asks), len(ans)


def run(me, out, clean, hook=None, auto=False, deny=None, state=STATE, answers=ANSWERS, now=None):
    now = now or time.time()
    st = load_state(state)
    prune(st, now)
    got = collect(st, me, clean, answers, now)
    dg = digest(answers, os.path.splitext(answers)[0] + ".json", now)
    made = auto_asks(st, me, out, clean, now) if auto else []
    pats = kit.load_deny(deny) if deny and os.path.exists(deny) else []
    n_ans, skip = answer(st, me, clean, hook, now, pats)
    n_open, n_out = write_out(st, out)
    bd = board(st, me, clean, now)
    bp = os.path.join(os.path.dirname(os.path.abspath(answers)), "claims_board.json")
    with open(bp + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"t": iso(now), "trust": "C-untrusted: other teams' claims, coordination only", "claims": bd}, f, ensure_ascii=False, indent=1)
    os.replace(bp + ".tmp", bp)
    save_state(st, state)
    r = {"got": got, "digest_q": dg, "asked": [a["qid"] for a in made], "answered": n_ans, "skipped": skip,
         "open_asks": n_open, "ans_rows": n_out, "claims": {"ours": len(st["claims"]), "board": len(bd)}}
    print("qa " + json.dumps(r, ensure_ascii=False))
    return r


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("run", "ask", "claim", "status"):
        p = sub.add_parser(name)
        p.add_argument("--state", default=STATE)
        p.add_argument("--answers", default=ANSWERS)
        if name in ("run", "ask", "claim"):
            p.add_argument("--team", required=True)
    r = sub.choices["run"]
    r.add_argument("--out", required=True)
    r.add_argument("--clean", required=True)
    r.add_argument("--hook", default=os.environ.get("QA_HOOK") or None)
    r.add_argument("--auto", action="store_true")
    r.add_argument("--deny")
    a_ = sub.choices["ask"]
    g = a_.add_mutually_exclusive_group(required=True)
    g.add_argument("--quest", type=int)
    g.add_argument("--spot", nargs=4, type=float, metavar=("MAP", "X", "Y", "R"))
    g.add_argument("--dungeon")
    g.add_argument("--ach", type=int)
    a_.add_argument("--to", default="*")
    a_.add_argument("--hours", type=float, default=ASK_HOURS)
    c_ = sub.choices["claim"]
    g2 = c_.add_mutually_exclusive_group(required=True)
    g2.add_argument("--dungeon")
    g2.add_argument("--ach", type=int)
    c_.add_argument("--name")
    c_.add_argument("--status", default="claimed", choices=["claimed", "doing", "done", "dropped"])
    c_.add_argument("--hours", type=float, default=24)
    c_.add_argument("--eta-h", type=float)
    c_.add_argument("--clean", default=os.path.expanduser("~/agw-share/clean"))
    c_.add_argument("--force", action="store_true")
    a = ap.parse_args()
    if a.cmd == "run":
        run(a.team, a.out, a.clean, a.hook, a.auto, a.deny, a.state, a.answers)
        return
    st = load_state(a.state)
    if a.cmd == "claim":
        now = time.time()
        prune(st, now)
        c, why = make_claim(st, a.team, a.clean, now, "dungeon" if a.dungeon else "ach", a.status, a.hours, a.force,
                            dungeon=a.dungeon, ach=a.ach, name=a.name, eta_h=a.eta_h)
        if c is None:
            print("REFUSED: " + str(why))
            sys.exit(1)
        save_state(st, a.state)
        print("OK " + json.dumps(c, ensure_ascii=False) + "（下一轮 share_sync 发出去）")
        return
    if a.cmd == "ask":
        now = time.time()
        prune(st, now)
        if len(st["asks"]) >= MAX_OPEN_ASKS:
            print(f"REFUSED: already {len(st['asks'])} open asks (max {MAX_OPEN_ASKS})")
            sys.exit(1)
        if a.quest:
            c = make_ask(st, a.team, "quest", a.to, now, a.hours, quest=a.quest)
        elif a.dungeon:
            c = make_ask(st, a.team, "dungeon", a.to, now, a.hours, dungeon=a.dungeon)
        elif a.ach:
            c = make_ask(st, a.team, "ach", a.to, now, a.hours, ach=a.ach)
        else:
            mp, x, y, rr = a.spot
            c = make_ask(st, a.team, "spot", a.to, now, a.hours, map=int(mp), x=x, y=y, r=rr)
        if c is None:
            print("REFUSED: bad ask")
            sys.exit(1)
        save_state(st, a.state)
        print("OK " + json.dumps(c, ensure_ascii=False) + "（下一轮 share_sync 发出去）")
        return
    print(json.dumps({"open_asks": list(st["asks"].values()), "answered_out": len(st["out"]), "seq": st["seq"],
                      "claims": list(st["claims"].values())},
                     ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
