"""外交官 v1：别队的 agent 发来的东西认不认、怎么回。只用标准库 + scripts/schema.py，不连网，没有大模型。

- 对方是谁只看部署（每个伙伴队一个 Runtime，队名写死在环境变量里），不看消息里写的。
- 只收 KINDS 里的四种。收下 = 放进自己账号的收件箱，等自己队的 agent 看；外交官自己不答应任何事，也碰不到角色、EC2、代码。
- 对方的字一律清洗（网址、像密钥的、像指令的去掉），C 级，只当线索。plan_text 是例外：要和编号对得上，原样存，看过再用。
"""
import hashlib
import json
import math
import os
import re
import sys

_D = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [_D, os.path.join(_D, "..", "scripts"), os.path.join(_D, "..", "raid")]     # 打包后 schema.py、wire.py 就在旁边
import schema as S  # noqa: E402
import wire as W  # noqa: E402

V = 1
TEXT_MAX = 1800
PLAN_MAX = 16_000               # plan_text 最多几个字节
AHEAD_MAX = 14 * 86400          # 约战最多约多远
INBOX_MAX = 500                 # 每个伙伴队收件箱最多几条（14 天自动清）
DECISIONS = {"accept", "decline", "counter"}
KINDS = {"about": set(), "message": {"text", "topic", "re"}, "answer": {"re", "decision", "note"},
         "propose": {"raid", "boss", "start_t", "leader", "teams", "plan", "plan_text", "note", "re"}}
USAGE = "send one data part: {v:1, kind: about|message|propose|answer, id: <TEAM>-<epoch>-<n>, ...}; see diplomat/README.md"


class Bad(ValueError):
    pass


def need(ok, why):
    if not ok:
        raise Bad(why)


def _str(m, k, rx):
    need(isinstance(m.get(k), str) and rx.match(m[k]), k)
    return m[k]


def _text(m, k, must=False):
    v = m.get(k)
    if v is None and not must:
        return None
    need(isinstance(v, str) and v.strip() and len(v) <= TEXT_MAX, f"{k}: 1-{TEXT_MAX} characters")
    return S.clean_text(v, TEXT_MAX)[0]


def plan_id(text):
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def check(m, sender, now):
    """→ (清洗过的一行, 没认的字段名)。不对就 Bad。sender 是部署时写死的伙伴队名。"""
    need(isinstance(m, dict) and m.get("v") == V, "v must be 1")
    kind = m.get("kind")
    need(isinstance(kind, str) and kind in KINDS, "kind")
    ignored = sorted(str(k)[:32] for k in set(m) - KINDS[kind] - {"v", "kind", "id"})[:10]
    if kind == "about":
        return {"kind": kind}, ignored
    row = {"v": V, "kind": kind, "id": _str(m, "id", S.MID_RE)}
    need(row["id"].rsplit("-", 2)[0] == sender, f"id must start with {sender}-")
    if m.get("re") is not None or kind == "answer":
        row["re"] = _str(m, "re", S.MID_RE)
    if kind == "message":
        row["text"] = _text(m, "text", True)
        if m.get("topic") is not None:
            row["topic"] = _str(m, "topic", S.TOPIC_RE)
    elif kind == "answer":
        need(isinstance(m.get("decision"), str) and m["decision"] in DECISIONS, "decision: accept|decline|counter")
        row["decision"] = m["decision"]
    else:
        row.update(raid=_str(m, "raid", W.RAID_RE), boss=_str(m, "boss", W.MARK_RE), leader=_str(m, "leader", S.TEAM_RE), plan=_str(m, "plan", W.PLAN_RE))
        t, teams = m.get("start_t"), m.get("teams")
        need(isinstance(t, (int, float)) and not isinstance(t, bool) and math.isfinite(t) and now < t <= now + AHEAD_MAX, "start_t: epoch seconds, within 14 days")
        need(isinstance(teams, list) and 2 <= len(teams) <= 8 and all(isinstance(x, str) and S.TEAM_RE.match(x) for x in teams)
             and len(set(teams)) == len(teams), "teams: 2-8 different team names")
        need(sender in teams and row["leader"] in teams, "teams must include you and the leader")
        row.update(start_t=int(t), teams=teams)
        if m.get("plan_text") is not None:
            p = m["plan_text"]
            need(isinstance(p, str) and len(p.encode("utf-8", "replace")) <= PLAN_MAX, f"plan_text: at most {PLAN_MAX} bytes")
            need(plan_id(p) == row["plan"], "plan does not match plan_text")
            row["plan_text"] = p
    if kind != "message":
        note = _text(m, "note")
        if note:
            row["note"] = note
    return row, ignored


def handle(m, me, sender, store, now):
    """store：about() → dict；count() → 几条；put(id, 行) → False = 早就有了。返回回给对方的字典。"""
    try:
        row, ignored = check(m, sender, now)
        if row["kind"] == "about":
            return {"v": V, "ok": True, "team": me, "about": store.about()}
        need(store.count() < INBOX_MAX, "inbox full, try later")
        new = store.put(row["id"], {**row, "from": sender, "got_t": int(now)})
    except (Bad, UnicodeError) as e:
        return {"v": V, "ok": False, "team": me, "error": str(e)[:200], "usage": USAGE}
    out = {"v": V, "ok": True, "team": me, "id": row["id"], "status": "stored" if new else "already_have"}
    if ignored:
        out["ignored"] = ignored
    return out


def dumps(o):
    return json.dumps(o, ensure_ascii=False, separators=(",", ":"))
