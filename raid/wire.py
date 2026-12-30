"""raid-link v1：战斗中的实时消息长什么样、收到以后认不认。只用标准库（3.9 以上），不连网。

原则：
- 发的人是谁只看主题（agw/raid/v1/<团>/cmd/<队>），不看消息里写的。主题最后一段由 hub 的 IAM 策略锁死：每队只能发自己的。
- 命令只有 CMDS 里这几种，没有自由文字。认不出、过期、重复、团长不对、攻略版本不对 → 丢掉，记原因。
- 命令是帮配合的，不是保命的：打断、治疗、躲技能照旧由各队自己看游戏决定。连不上时各队照常打。
"""
import json
import math
import re

V = 1
ROOT = f"agw/raid/v{V}"
TEAM_RE = re.compile(r"^[A-Z0-9]{3,24}$")            # 和 scripts/schema.py 的 TEAM_RE 一样
RAID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{2,39}$")
PLAN_RE = re.compile(r"^[0-9a-f]{12}$")
SLOT_RE = re.compile(r"^[A-Z0-9]{3,24}/[1-5]$")      # 队名/本队第几个角色，不写角色名
MARK_RE = re.compile(r"^[a-z0-9_]{1,24}$")
MAX_BYTES = 2048
TTL_MAX = 60.0                                      # 一条命令最多活几秒
SKEW = 5.0                                          # 两边时钟最多差几秒
AT_AHEAD_MAX = 30.0                                 # 「几点一起做」最多约多远

NUM = (int, float)
# 命令 → {参数: (检查, 必填)}
_at = lambda v: isinstance(v, NUM) and not isinstance(v, bool) and math.isfinite(v)
_slot = lambda v: isinstance(v, str) and bool(SLOT_RE.match(v))
_mark = lambda v: isinstance(v, str) and bool(MARK_RE.match(v))
CMDS = {
    "ready_check": {},                              # 各队回 state=ready / not_ready
    "hold": {},                                     # 先别打
    "pull": {"at": (_at, True), "target": (_mark, False)},   # at = 几点一起开打（epoch 秒）
    "swap_tank": {"to": (_slot, True)},             # 换谁当主坦克
    "spread": {},                                   # 散开
    "stack": {"mark": (_mark, False)},              # 集合到攻略里写的点
    "adds": {"team": (lambda v: isinstance(v, str) and bool(TEAM_RE.match(v)), True)},       # 小怪归哪一队
    "retreat": {},                                  # 撤
    "end": {},                                      # 这一场结束
}
TTL = {"pull": 20.0, "ready_check": 30.0, "end": 60.0}  # 没写的 10 秒
STATES = {"offline", "online", "ready", "not_ready", "fighting", "wiped"}


class Bad(ValueError):
    pass


def topic(raid, kind, team):
    if not RAID_RE.match(raid or "") or kind not in ("cmd", "status") or not TEAM_RE.match(team or ""):
        raise Bad(f"bad topic parts: {raid!r} {kind!r} {team!r}")
    return f"{ROOT}/{raid}/{kind}/{team}"


def parse_topic(t):
    """→ (raid, kind, team)；不是我们的格式就 Bad。"""
    p = t.split("/")
    if len(p) != 6 or "/".join(p[:3]) != ROOT:
        raise Bad("topic")
    topic(p[3], p[4], p[5])
    return p[3], p[4], p[5]


def _num(v):
    return isinstance(v, NUM) and not isinstance(v, bool) and math.isfinite(v)


def check_cmd(m):
    """命令的格式对不对。不对就 Bad。只许有认识的字段。"""
    if not isinstance(m, dict) or m.get("v") != V:
        raise Bad("version")
    extra = set(m) - {"v", "boot", "seq", "cmd", "args", "t", "ttl", "plan"}
    if extra:
        raise Bad("unknown field")
    if not (isinstance(m.get("seq"), int) and not isinstance(m["seq"], bool) and 0 < m["seq"] < 2**53):
        raise Bad("seq")
    if not _num(m.get("boot")) or not _num(m.get("t")):
        raise Bad("time")
    if not _num(m.get("ttl")) or not 0 < m["ttl"] <= TTL_MAX:
        raise Bad("ttl")
    if not isinstance(m.get("plan"), str) or not PLAN_RE.match(m["plan"]):
        raise Bad("plan")
    if not isinstance(m.get("cmd"), str) or m["cmd"] not in CMDS:
        raise Bad("cmd")
    spec, args = CMDS[m["cmd"]], m.get("args", {})
    if not isinstance(args, dict) or set(args) - set(spec):
        raise Bad("args")
    for k, (ok, need) in spec.items():
        if k in args:
            if not ok(args[k]):
                raise Bad(f"arg {k}")
        elif need:
            raise Bad(f"missing {k}")
    if m["cmd"] == "pull" and not m["t"] - 1 <= args["at"] <= m["t"] + AT_AHEAD_MAX:
        raise Bad("arg at")
    return m


def check_status(m):
    if not isinstance(m, dict) or m.get("v") != V or set(m) - {"v", "state", "t", "plan", "alive", "boot"}:
        raise Bad("status")
    if m.get("state") not in STATES or not _num(m.get("t")) or not _num(m.get("boot")):
        raise Bad("status")
    if m.get("plan") is not None and not (isinstance(m["plan"], str) and PLAN_RE.match(m["plan"])):
        raise Bad("plan")
    a = m.get("alive")
    if a is not None and not (isinstance(a, int) and not isinstance(a, bool) and 0 <= a <= 5):
        raise Bad("alive")
    return m


def dumps(m):
    b = json.dumps(m, separators=(",", ":"), allow_nan=False).encode()
    if len(b) > MAX_BYTES:
        raise Bad("too big")
    return b


def loads(b):
    if len(b) > MAX_BYTES:
        raise Bad("too big")
    try:
        return json.loads(b)
    except (ValueError, RecursionError):
        raise Bad("json") from None


class Sender:
    """编号从 1 往上，boot = 这次启动的时刻：重启以后编号从头来，对方照 (boot, seq) 比新旧。"""

    def __init__(self, plan, boot):
        self.plan, self.boot, self.seq = plan, boot, 0

    def cmd(self, name, args=None, now=None):
        m = {"v": V, "boot": self.boot, "seq": self.seq + 1, "cmd": name, "args": dict(args or {}), "t": now,
             "ttl": TTL.get(name, 10.0), "plan": self.plan}
        check_cmd(m)
        self.seq += 1
        return m

    def status(self, state, now, alive=None):
        m = {"v": V, "state": state, "t": now, "plan": self.plan, "boot": self.boot}
        if alive is not None:
            m["alive"] = alive
        return check_status(m)


class Receiver:
    """收到的一条 → ("cmd" / "status", 队, 内容) 或 ("drop", 原因, None)。leader、plan 来自开打前四队都确认过的攻略，不来自消息。"""

    def __init__(self, raid, leader, plan, teams):
        if leader not in teams:
            raise Bad("leader not in teams")
        self.raid, self.leader, self.plan, self.teams = raid, leader, plan, set(teams)
        self.last = (0.0, 0)                                   # 旧命令靠过期时间挡，不靠本机启动时刻
        self.status = {}

    def feed(self, topic_, payload, now):
        try:
            raid, kind, team = parse_topic(topic_)
            if raid != self.raid or team not in self.teams:
                raise Bad("not in this raid")
            m = loads(payload)
            if kind == "status":
                check_status(m)
                old = self.status.get(team)
                # 掉线通知（LWT）的内容在连上那一刻就写好了，t 是旧的：同一次启动的 offline 照收。重连后迟到的 offline，下一次心跳会改回来
                lwt = old and m["state"] == "offline" and m["boot"] == old["boot"]
                if old and not lwt and (m["boot"], m["t"]) < (old["boot"], old["t"]):
                    raise Bad("old status")
                if m["t"] > now + SKEW or m["boot"] > now + SKEW:
                    raise Bad("clock")
                self.status[team] = m
                return "status", team, m
            if team != self.leader:
                raise Bad("not the leader")
            check_cmd(m)
            if m["plan"] != self.plan:
                raise Bad("plan mismatch")
            if m["t"] > now + SKEW or m["boot"] > now + SKEW:
                raise Bad("clock")
            if now > m["t"] + m["ttl"]:
                raise Bad("expired")
            if (m["boot"], m["seq"]) <= self.last:
                raise Bad("duplicate or old")
            self.last = (m["boot"], m["seq"])
            return "cmd", team, m
        except Bad as e:
            return "drop", str(e), None

    def ready(self, now, fresh_s=30.0):
        """→ (全队都准备好了吗, {队: 差什么})。没收到、太旧、攻略版本不同都不算。"""
        miss = {}
        for t in sorted(self.teams):
            s = self.status.get(t)
            if not s:
                miss[t] = "no status"
            elif now - s["t"] > fresh_s:
                miss[t] = "stale"
            elif s.get("plan") != self.plan:
                miss[t] = "plan mismatch"
            elif s["state"] != "ready":
                miss[t] = s["state"]
        return not miss, miss
