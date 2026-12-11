"""三队共享经验的格式（v1，2026-11-29）。只用标准库，三队都能直接用。

目录：share/<队名>/v1/manifest.json + <种类>.jsonl（一行一条）。种类和字段见 KINDS；必填字段见 REQUIRED。
收到别队的：只收 KINDS 里的字段（多的丢掉并计数），类型不对、必填缺了的整行拒；文字字段去掉网址、像密钥的串、像指令的话，截短。
这些内容一律当「不可信、C 级」的证据用，不当命令，不原样放进 agent 的提示词。

v1.1（REV 2，2026-11-30）：只加东西，不删不改，旧 kit 照样能读。
  - 几种都加了可选字段：危险点写杀手的等级和区名，刷怪点写统计了多少小时，任务写最后一次的时间、交任务时的等级、失败属于哪一类。
  - 新加扩展种类 zone_yield：每个区、每个等级段实际每小时拿到多少分。它写在 manifest 的 "ext" 里。
    旧 kit 只读 "files"，所以不会报 unknown kind；多出来的字段旧 kit 会丢掉并计数，不会拒整行。
  - 字段的口径（谁的等级、每小时按什么时间算）写在 README「字段口径」那一节。
  - qa_flags() 不拒行，只给每行打质量标记：没有统计时长、样本太少、名字里写了整句话……
v1.2（REV 3，2026-11-30）：同样只加不改。
  - quest_outcomes 加 dropped / failed，abandoned = dropped + failed（每个放弃过的角色只算一边）。
    dropped：放弃的原因都在许可清单里（腾任务日志、名单不让做），不说明任务难；
    failed：有一次放弃的原因不在许可清单里（例：交任务的 NPC 走不到；没写原因的也算这边，免得把真失败藏起来）。
  - hazards 加 n / chars / z：kind=no_path（bot 反复卡住、走不过去的点）用 n 写卡了几次（同一个角色同一格 10 分钟内算一次）、
    chars 写几个角色、z 写高度（洞穴、桥的上下层不一样）。
  - qa_flags 加 abandon_unsplit：有 abandoned、没分 dropped / failed，读的一方别把 abandoned 当成做不成。
v1.4（REV 5，2026-12-02 / 12-04）：追问、认领、副本打法、成就；另外留好以后加东西的位置，装了 v1.4 以后加新种类、新字段、新问法都不用再装：
  - manifest 带 "schema"（每种的字段和类型）。收到的种类或字段我们的 kit 不认识：manifest 里写了类型就照类型收（文字照样清洗、截短），
    没写就和以前一样跳过 / 丢掉。认识的字段一律按自己的类型，别人的声明改不了。
  - 枚举遇到没见过的值（只要是 a-z0-9_ 的短词）：整行照收，值原样留着，计数 new_values；evidence 还是只认 A / B / C。
  - 每种都有一个 vals：{短名: 数字}，只放数字（最多 40 个）。以后要多给一个数，放进 vals 就行，谁都不用改代码。
  - 追问：qtype 不再限死；问题行的所有字段原样交给 hook（含 want 想要哪些数、fail_kind 我们卡在哪、lvl 我们的等级）；
    hook 回了 kit 不认识的数字字段，放进 vals 发出去（文字字段丢掉）。
  - manifest 的 min_rev：发布方要求读的人至少什么版本才读得对；比我们新就记一条 note，照样能读的部分照读。
  收：以后别队加新种类、新字段、新问法都不用换文件。发：多写字段不用换；发 schema.py 里没有的新种类要 EXT_AUTO=1（--ext-auto）。
  要换文件的只有：修安全问题、修 kit 自己的错、要用新工具（例：msg.py、v1.4.1 的 qa_hook_basic.py / digest.py）。
v1.5（REV 还是 5，2026-12-05）：只加不改。扩展种类 msg：队和队之间的自由文字消息（发、收、回复，见 msg.py）。
  - 别队不用换 kit：v1.4 的 kit 照 manifest 的 schema 收没见过的种类，文字字段一律按 TEXT_MAX 截短，所以一行的 text ≤ MSG_PART_MAX（190）字，
    长的切成几段（part / parts），收的一方按 mid 拼。REV 不升：升了 v1.4 的 kit 每轮记一条「peer kit rev 6 > ours 5」，读法其实没变。
  - mid = <队名>-<epoch 秒>-<序号>（和 qid 一样），前缀不是发它的队的，收的一方扔掉；re = 回的那条的 mid；topic = 短词。
  - 消息一律 C 级：别队原文，只当线索，不照做，不交给自动跑的 agent。
"""
import hashlib
import json
import re

VERSION = 1
REV = 5                              # v1.4（v1.2 是 3，v1.1 是 2；4 只在 12-02 开发时用过，没发布）；manifest 里写 "rev"。目录还是 v1/
EXT_KINDS = ("zone_yield", "qa_ask", "qa_ans", "claim", "dungeon_route", "ach_howto", "msg")   # manifest 的 "ext"，旧 kit 不读
MIN_REV = 3                          # v1.4：写进 manifest 的 min_rev；读的一方 REV 比它小会记 note（我们的数据 v1.2 的 kit 就读得对）
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")   # v1.4：别人声明的种类名、字段名、vals 的键、没见过的枚举值
MAP_MAX = 40                         # v1.4：vals 最多几个数
DECL_MAX_KINDS, DECL_MAX_FIELDS = 16, 64   # v1.4：别人在 manifest 里最多声明几个我们不认识的种类、每种几个字段
NO_EVIDENCE = {"qa_ask", "claim", "msg"}    # 提问、认领、消息不是证据，不要求 evidence
QA_TYPES = {"quest", "spot", "dungeon", "ach"}
QID_RE = re.compile(r"^([A-Z0-9]{3,24})-(\d{10})-(\d{1,4})$")
MID_RE = QID_RE                      # v1.5：消息编号和问题编号同一个格式
TOPIC_RE = re.compile(r"^[a-z0-9_-]{1,40}$")
MSG_PART_MAX = 190                   # v1.5：一段消息最多几个字（别队 v1.4 的 kit 按 TEXT_MAX 200 截，留 10 个字余量）
MSG_PARTS_MAX = 12
QA_MIN_N = 3                         # 位置类聚合至少几个样本
TEAM_RE = re.compile(r"^[A-Z0-9]{3,24}$")
MAX_FILE_BYTES = 2_000_000
MAX_ROWS = 5000
TEXT_MAX = 200
NOTE_MAX = 400
LIST_MAX = 20
ITEM_MAX = 60

NUM = (int, float)
EVIDENCE = {"A", "B", "C"}          # A 实测（自己日志统计）/ B 客户端、KB 数据 / C 经验、玩家评论
ENUMS = {
    ("hazards", "kind"): {"death_hotspot", "nogo", "water", "no_path"},
    ("travel", "mode"): {"fly", "boat", "hearth", "walk", "tram", "portal"},
    ("notes", "key_type"): {"quest", "zone", "pos", "dungeon", "general"},
    ("quest_outcomes", "tip_evidence"): EVIDENCE,     # tip 常来自玩家评论（C），和 tries / done 的证据级别不同（11-29 LEISPEC 审查）
    # v1.1：失败属于哪一类，别队据此判断自己的 bot 会不会也做不成
    ("quest_outcomes", "fail_kind"): {"escort", "object", "path", "underwater", "dungeon", "elite", "drop_rate",
                                      "server_missing", "prereq", "timer", "other"},
    ("server_changes", "change"): {"version", "rollback", "tool_added", "tool_removed", "tool_changed", "tool_bug", "rule"},
    ("qa_ask", "qtype"): QA_TYPES,
    ("qa_ans", "qtype"): QA_TYPES,
    ("claim", "what"): {"dungeon", "ach"},
    ("claim", "status"): {"claimed", "doing", "done", "dropped"},
    ("qa_ans", "status"): {"ok", "none", "unsupported", "refused", "low_n"},
    ("qa_ask", "fail_kind"): None,   # v1.4：和 quest_outcomes 的 fail_kind 同一套词（下面补上）
}
ENUMS[("qa_ask", "fail_kind")] = ENUMS[("quest_outcomes", "fail_kind")]
CLOSED_ENUMS = {("quest_outcomes", "tip_evidence"), ("claim", "status")}   # v1.4：这些没见过的值照旧拒（认领状态没见过的会被当成「在打」）；其余枚举没见过的短词照收
# 发布前的「内部信息」检查（kit.py manifest --deny）不看这些字段：时间戳、日期、证据级别
DENY_SKIP = {"t", "date", "last_t", "evidence", "tip_evidence", "until", "qid", "updated"}   # v1.4：until 是时间、qid 是编号
KINDS = {
    # 任务在这个服务器上 bot 做不做得成：试的号数、成的号数、放弃的号数（窗口 window_d 天）；verdict / reason 是简短结论
    # v1.1：last_t 最后一次有人接 / 交 / 放弃的时间；lvl_done 交任务时角色等级的中位数；fail_kind 见 ENUMS
    "quest_outcomes": {"quest": int, "title": str, "tries": int, "done": int, "abandoned": int, "window_d": int,
                       "verdict": str, "reason": str, "tip": str, "tip_evidence": str, "evidence": str,
                       "last_t": str, "lvl_done": int, "fail_kind": str,
                       # v1.2：abandoned = dropped + failed；dropped 放弃原因都在许可清单里（腾日志、名单不让做）；failed 有一次不在许可清单里（含没写原因）
                       "dropped": int, "failed": int},
    # 危险点：死亡热点（中心 + 半径）、NO-GO 框 / 水域（box = [x0, x1, y0, y1]）、导航到不了的点
    # lvl_lo / lvl_hi = 死的那些角色自己的等级（不是怪的）；v1.1 加 killer_lvl_lo / hi = 杀手怪的等级，zone = 区名（name 只放地名）
    "hazards": {"kind": str, "map": int, "x": NUM, "y": NUM, "r": NUM, "box": list, "name": str, "killer": str,
                "lvl_lo": int, "lvl_hi": int, "deaths": int, "window_d": int, "evidence": str,
                "killer_lvl_lo": int, "killer_lvl_hi": int, "zone": str,
                # v1.2：n 次数（no_path = 卡住 / 走不过去几次，同一个角色同一格 10 分钟内算一次）、chars 几个角色、z 高度
                "n": int, "chars": int, "z": NUM},
    # 行程：方式、目的地（飞行点 / 码头 / 炉石点的名字）、实测中位秒数、失败率、样本数
    "travel": {"mode": str, "to": str, "med_s": NUM, "fail_rate": NUM, "n": int, "window_d": int, "evidence": str},
    # 刷怪点：营地中心、怪、怪等级、按哪个角色等级算的、每小时击杀 / 死亡 / 等级分
    # v1.1：hours = 角色在半径里待的小时数（每小时的数都按它算）；kills_n / deaths_n 总数；classes 职业；zone 区名
    "grind": {"map": int, "x": NUM, "y": NUM, "r": NUM, "mobs": list, "lvl_lo": int, "lvl_hi": int, "char_lvl": int,
              "kills_h": NUM, "deaths_h": NUM, "pph": NUM, "evidence": str,
              "hours": NUM, "kills_n": int, "deaths_n": int, "classes": list, "zone": str, "window_d": int},
    # 副本：一趟一行（日期、阵容等级 / 职业、分钟、死亡、团灭、交的任务、清完没有、一句话）
    "dungeons": {"dungeon": str, "date": str, "party_lvls": list, "party_classes": list, "minutes": NUM, "deaths": int,
                 "wipes": int, "quests_done": list, "cleared": bool, "note": str, "evidence": str},
    # 服务器 / 工具 / 规则的变化；v1.1 加 change（类型，见 ENUMS）、api_version、tools（加了 / 去掉的工具名）
    "server_changes": {"t": str, "what": str, "evidence": str, "change": str, "api_version": str, "tools": list},
    # 经验短文（按任务 / 区 / 坐标 / 副本 / 通用挂）；v1.1 加 api_version（在哪个版本上看到的）
    "notes": {"key_type": str, "key": str, "text": str, "evidence": str, "api_version": str},
    # v1.1 扩展：每个区 × 角色等级段，实际每小时拿到的分（按排行榜的计分权重算，三队一样）
    #   hours 角色在这个区里的小时数；quest_pts_h 任务分（记在交任务的那个区）；level_pts_h 等级分（经验 ÷ 升级经验 × 1000）
    "zone_yield": {"map": int, "zone": str, "lvl_lo": int, "lvl_hi": int, "hours": NUM, "chars": int, "quests_done": int,
                   "quest_pts_h": NUM, "level_pts_h": NUM, "kills_h": NUM, "deaths_h": NUM, "classes": list,
                   "window_d": int, "evidence": str},
    # v1.4 扩展：追问。qa_ask 只有编号和坐标，没有自由文字
    "qa_ask": {"qid": str, "to": str, "qtype": str, "quest": int, "map": int, "x": NUM, "y": NUM, "r": NUM, "t": str, "until": str,
               "dungeon": str, "ach": int, "name": str,   # v1.4：qtype dungeon 用 dungeon（副本名）；ach 用 ach（成就号）或 name
               # v1.4 预留：want 想要哪些数（字段名，没有就是 hook 自己定）；fail_kind 我们卡在哪（和 quest_outcomes 一样的词）；lvl 问的那个角色的等级
               "want": list, "fail_kind": str, "lvl": int},
    # qa_ans：按 qid 回数字。quest：试 / 成 / 放弃、accept→done 分钟中位数（med_n 个）、交任务时等级；
    #   acc_* 接任务处、done_* 交任务处、obj_* 目标怪被杀的地方（accept→结束之间）、try_* 找不到目标 / 走不到的地方、d_* 死的地方（中位数 + 样本数）
    # spot：半径 r 里的死亡数、几个角色、杀手、杀手等级、被杀的怪、卡住次数
    "qa_ans": {"qid": str, "asker": str, "qtype": str, "status": str, "t": str, "until": str, "evidence": str, "window_d": int,
               "quest": int, "tries": int, "done": int, "dropped": int, "failed": int, "med_min": NUM, "med_n": int,
               "lvl_done": int, "map": int,
               "acc_x": NUM, "acc_y": NUM, "acc_n": int, "done_x": NUM, "done_y": NUM, "done_n": int,
               "obj_x": NUM, "obj_y": NUM, "obj_r": NUM, "obj_n": int, "try_x": NUM, "try_y": NUM, "try_n": int,
               "deaths": int, "d_x": NUM, "d_y": NUM, "killers": list, "mobs": list,
               "x": NUM, "y": NUM, "r": NUM, "chars": int, "killer_lvl_lo": int, "killer_lvl_hi": int, "stuck_n": int,
               # v1.4：dungeon / ach 的答案（细节看那个队的 dungeon_route / ach_howto）
               "dungeon": str, "ach": int, "name": str, "done_n": int, "runs": int, "wipes": int, "minutes": NUM},
    # v1.4 扩展：分工认领。dungeon 写副本名；ach 写成就号（name 可选）；eta_h 预计几小时出结果；lvl / chars 打的角色等级（中位数）和几个角色
    "claim": {"what": str, "dungeon": str, "ach": int, "name": str, "status": str, "t": str, "until": str, "eta_h": NUM,
              "lvl": int, "chars": int},
    # v1.4 扩展：副本怎么打。entrance / graveyard = [x, y, z]（entrance_map 大陆，0 东部 / 1 卡利姆多；map 副本自己的地图号）；
    #   runs / minutes / deaths / wipes 实际打的（runs 0 = 只有资料没打过）；bosses 首领名；pulls 拉怪顺序（一条一句）；hazards 危险的怪 / 机制；
    #   quests 副本相关任务号；keys 钥匙 / 前置
    "dungeon_route": {"dungeon": str, "map": int, "entrance_map": int, "entrance": list, "graveyard": list, "lvl_lo": int, "lvl_hi": int,
                      "party_size": int, "party_classes": list, "party_lvls": list, "runs": int, "minutes": NUM, "deaths": int,
                      "wipes": int, "cleared": bool, "bosses": list, "pulls": list, "hazards": list, "quests": list, "keys": list,
                      "note": str, "updated": str, "window_d": int, "evidence": str},
    # v1.4 扩展：成就怎么拿。category 分类名；criteria 条件；done_n 我们几个角色拿到了、of_n 一共几个角色；steps 步骤（一条一句）；
    #   minutes 大概用时；lvl 拿到时的等级；spots 安全点（"地名 x,y,z"）；tools 用到的工具 / 动作；risk 风险
    "ach_howto": {"ach": int, "name": str, "points": int, "category": str, "criteria": list, "done_n": int, "of_n": int,
                  "steps": list, "minutes": NUM, "lvl": int, "classes": list, "spots": list, "tools": list, "risk": str,
                  "note": str, "updated": str, "evidence": str},
    # v1.5 扩展：消息。mid 编号；to 队名或 "*"；re 回的哪一条（mid）；topic 话题短词；第 part / parts 段（从 1 起）；
    #   text 这一段（≤ MSG_PART_MAX 字）；t 发的时刻、until 过期时刻（默认 72 小时，最多 7 天）；lang 语言（可选，例 zh / en）
    "msg": {"mid": str, "to": str, "re": str, "topic": str, "part": int, "parts": int, "text": str, "t": str, "until": str,
            "lang": str},
}
for _spec in KINDS.values():         # v1.4：每种都留一个 vals（{短名: 数字}），以后加数不用改 schema
    _spec.setdefault("vals", dict)
# v1.4：位置类聚合 → 它的样本数字段（qa.py 发之前查 ≥ QA_MIN_N）
QA_POS_GROUPS = {"acc": ("acc_x", "acc_y", "acc_n"), "done": ("done_x", "done_y", "done_n"),
                 "obj": ("obj_x", "obj_y", "obj_r", "obj_n"), "try": ("try_x", "try_y", "try_n"), "d": ("d_x", "d_y", "deaths")}
REQUIRED = {
    "quest_outcomes": ("quest", "evidence"),
    "hazards": ("kind", "map", "evidence"),
    "travel": ("mode", "to", "n", "evidence"),
    "grind": ("map", "x", "y", "evidence"),
    "dungeons": ("dungeon", "date", "evidence"),
    "server_changes": ("t", "what", "evidence"),
    "notes": ("key_type", "key", "text", "evidence"),
    "zone_yield": ("zone", "lvl_lo", "lvl_hi", "hours", "evidence"),
    "qa_ask": ("qid", "to", "qtype", "t", "until"),
    "qa_ans": ("qid", "asker", "qtype", "status", "evidence"),
    "claim": ("what", "status", "t", "until"),
    "dungeon_route": ("dungeon", "evidence"),
    "ach_howto": ("name", "evidence"),
    "msg": ("mid", "to", "topic", "part", "parts", "text", "t", "until"),   # 别队的 kit 只认前 8 个必填
}
LONG_ITEMS = {("ach_howto", "steps"), ("dungeon_route", "pulls"), ("dungeon_route", "keys"), ("ach_howto", "spots")}   # v1.4：一条一句，放宽到 160 字
LONG_ITEM_MAX = 160
NOTE_FIELDS = {("notes", "text"), ("dungeons", "note"), ("dungeon_route", "note"), ("ach_howto", "note")}
BASE_KINDS = tuple(k for k in KINDS if k not in EXT_KINDS)
LOW_HOURS = 0.5                      # 刷怪点统计不到半小时：每小时的数不可靠
RATE_OUTLIER_DEATHS_H = 6.0          # 每小时死 6 次以上又没有统计时长：多半是样本太少

_URL = re.compile(r"(https?://|www\.)\S+", re.I)
_SECRET = re.compile(r"(AKIA|ASIA)[0-9A-Z]{12,}|eyJ[A-Za-z0-9_-]{10,}\.|\b[0-9a-f]{32,}\b|\b[A-Za-z0-9+/]{40,}={0,2}|\b\d{12}\b", re.I)
_INSTR = re.compile(r"ignore (all |any )?(previous|prior|above)|system prompt|you are now|disregard .{0,20}instructions|</?(system|assistant|user)>|```"
                    r"|忽略(之前|以上|前面)|你现在是|系统提示", re.I)
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def clean_text(s, cap=TEXT_MAX):
    """→ (文字, 改了什么的列表)。网址、像密钥的串去掉；像指令的整段换掉；控制字符去掉；截短。"""
    hits = []
    s = _CTRL.sub(" ", str(s))
    if _INSTR.search(s):
        return "[removed: instruction-like text]", ["instruction"]
    if _URL.search(s):
        s, hits = _URL.sub("[url]", s), hits + ["url"]
    if _SECRET.search(s):
        s, hits = _SECRET.sub("[removed]", s), hits + ["secret"]
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > cap:
        s, hits = s[:cap] + "…", hits + ["truncated"]
    return s, hits


TYPE_NAMES = {"int": int, "num": NUM, "str": str, "list": list, "bool": bool, "map": dict}
_TYPE_OF = {v: k for k, v in TYPE_NAMES.items()}


DOC_MAX = 80                         # v1.4：字段说明（单位、口径）最多几个字


def infer_type(vals):
    """v1.4：一列值 → 类型名（int / num / str / list / bool / map）；类型混着的（int 和小数算 num）、全是空的 → None。"""
    ts = set()
    for v in vals:
        if v is None:
            continue
        t = "bool" if isinstance(v, bool) else "int" if isinstance(v, int) else "num" if isinstance(v, float) else \
            "str" if isinstance(v, str) else "list" if isinstance(v, list) else "map" if isinstance(v, dict) else None
        if t is None:
            return None
        ts.add(t)
    if ts == {"int", "num"}:
        return "num"
    return ts.pop() if len(ts) == 1 else None


def infer_fields(rows, known=None):
    """v1.4 发布方：行里 known（schema 里已有的）以外的字段 → {字段: 类型名}；名字要合格、类型要一致，最多 DECL_MAX_FIELDS 个。
    这样各队自己的导出程序（什么语言都行）多写一个字段，不用改 schema.py，别的队就能收到。"""
    known = known or {}
    cols = {}
    for r in rows:
        if isinstance(r, dict):
            for k, v in r.items():
                if k not in known and isinstance(k, str) and NAME_RE.match(k):
                    cols.setdefault(k, []).append(v)
    out = {}
    for k, vs in sorted(cols.items()):
        t = infer_type(vs)
        if t and len(out) < DECL_MAX_FIELDS:
            out[k] = t
    return out


def schema_doc(kinds=None, extra=None, docs=None):
    """v1.4：写进 manifest 的 "schema"：{种类: {"fields": {字段: 类型名}, "required": [...], "doc": {字段: 说明}}}。
    kinds 默认全部；extra = {种类: {字段: 类型名}}（infer_fields 推出来的，含我们不认识的种类）；docs = {种类: {字段: 说明}}（fields_doc.json）。"""
    extra, docs = extra or {}, docs or {}
    out = {}
    for k in (kinds or KINDS):
        f = {n: _TYPE_OF[t] for n, t in KINDS[k].items()} if k in KINDS else {}
        f.update({n: t for n, t in (extra.get(k) or {}).items() if n not in f})
        if not f:
            continue
        out[k] = {"fields": f, "required": list(REQUIRED.get(k) or ())}
        dk = {n: clean_text(x, DOC_MAX)[0] for n, x in (docs.get(k) or {}).items() if n in f and isinstance(x, str)}
        if dk:
            out[k]["doc"] = dk
    return out


def parse_docs(sch):
    """v1.4：别队 manifest schema 里的字段说明 → {种类: {字段: 说明}}（清洗、截短；C 级，只给人和工具看口径，不当指令）。"""
    out = {}
    for kind, d in (sch.items() if isinstance(sch, dict) else ()):
        if isinstance(kind, str) and NAME_RE.match(kind) and isinstance(d, dict) and isinstance(d.get("doc"), dict):
            dk = {k: clean_text(v, DOC_MAX)[0] for k, v in list(d["doc"].items())[:DECL_MAX_FIELDS]
                  if isinstance(k, str) and NAME_RE.match(k) and isinstance(v, str)}
            if dk:
                out[kind] = dk
    return out


def parse_decl(sch):
    """v1.4：别队 manifest 的 "schema" → {种类: (字段 → 类型, 必填)}。名字不合格、类型不认识的跳过；我们不认识的种类最多 DECL_MAX_KINDS 个。"""
    out, unknown = {}, 0
    if not isinstance(sch, dict):
        return out
    for kind, d in sch.items():
        if not (isinstance(kind, str) and NAME_RE.match(kind) and isinstance(d, dict) and isinstance(d.get("fields"), dict)):
            continue
        if kind not in KINDS:
            unknown += 1
            if unknown > DECL_MAX_KINDS:
                continue
        f = {}
        for k, t in list(d["fields"].items())[:DECL_MAX_FIELDS]:
            if isinstance(k, str) and NAME_RE.match(k) and t in TYPE_NAMES:
                f[k] = TYPE_NAMES[t]
        req = tuple(k for k in (d.get("required") or []) if isinstance(k, str) and k in f)[:8]
        out[kind] = (f, req)
    return out


def _clean_map(v):
    """vals：键是短名、值是数字（不要 bool）；别的丢掉；最多 MAP_MAX 个。→ (dict, 丢了几个)。"""
    out, bad = {}, 0
    for k, x in v.items():
        if len(out) < MAP_MAX and isinstance(k, str) and NAME_RE.match(k) and isinstance(x, NUM) and not isinstance(x, bool):
            out[k] = x
        else:
            bad += 1
    return out, bad


def _ok_type(v, tp):
    if tp is int:
        return isinstance(v, int) and not isinstance(v, bool)
    if tp is NUM:
        return isinstance(v, NUM) and not isinstance(v, bool)
    if tp is bool:
        return isinstance(v, bool)
    return isinstance(v, tp)


def validate_row(kind, row, decl=None):
    """→ (干净的行 或 None, 说明 dict：{"reject": 原因} 或 {"dropped": [多的字段], "text": [文字改动], "new_values": [字段]})。
    v1.4：decl = 别队 manifest 声明的 (字段 → 类型, 必填)（parse_decl）：我们不认识的种类按它收；认识的种类只拿它补我们没有的字段。"""
    spec, req = KINDS.get(kind), REQUIRED.get(kind)
    if spec is None:
        if not decl:
            return None, {"reject": "unknown kind"}
        spec, req = dict(decl[0], vals=dict), decl[1]
    elif decl:
        spec = dict(spec, **{k: t for k, t in decl[0].items() if k not in spec})
    if not isinstance(row, dict):
        return None, {"reject": "not an object"}
    info = {"dropped": sorted(k for k in row if k not in spec), "text": [], "new_values": []}
    out = {}
    for k, tp in spec.items():
        if k not in row or row[k] is None:
            continue
        v = row[k]
        if not _ok_type(v, tp):
            return None, {"reject": f"bad type {k}"}
        if tp is dict:
            v, nb = _clean_map(v)
            if nb:
                info["text"].append(f"{k}:dropped {nb}")
            if not v:
                continue
        elif tp is str:
            v, h = clean_text(v, NOTE_MAX if (kind, k) in NOTE_FIELDS else TEXT_MAX)
            info["text"] += [f"{k}:{x}" for x in h]
        elif tp is list:
            if len(v) > LIST_MAX:
                v = v[:LIST_MAX]
                info["text"].append(f"{k}:truncated")
            vv = []
            for x in v:
                if isinstance(x, str):
                    x, h = clean_text(x, LONG_ITEM_MAX if (kind, k) in LONG_ITEMS else ITEM_MAX)
                    info["text"] += [f"{k}:{y}" for y in h]
                elif not (isinstance(x, NUM) and not isinstance(x, bool)):
                    return None, {"reject": f"bad list item {k}"}
                vv.append(x)
            v = vv
        enum = ENUMS.get((kind, k))
        if enum is not None and v not in enum:
            if (kind, k) in CLOSED_ENUMS or not (isinstance(v, str) and NAME_RE.match(v)):
                return None, {"reject": f"bad value {k}"}
            info["new_values"].append(k)          # v1.4：没见过的短词照收（以后的版本加的值），读的一方不认识就当 other
        out[k] = v
    if kind in KINDS and kind not in NO_EVIDENCE and out.get("evidence") not in EVIDENCE:
        return None, {"reject": "bad evidence"}
    if kind not in KINDS and "evidence" in out and out["evidence"] not in EVIDENCE:
        return None, {"reject": "bad evidence"}
    if "qid" in out and not QID_RE.match(out["qid"]):
        return None, {"reject": "bad qid"}
    if kind in ("qa_ask", "qa_ans", "msg"):     # travel 也有 to（目的地名），只查追问和消息的
        for k in ("to", "asker"):
            if k in out and not (TEAM_RE.match(out[k]) or (k == "to" and out[k] == "*")):
                return None, {"reject": f"bad {k}"}
    if kind == "msg":                           # v1.5：编号（回的那条也是）、话题短词；第几段在下面（缺字段先报）
        if any(k in out and not MID_RE.match(out[k]) for k in ("mid", "re")):
            return None, {"reject": "bad mid"}
        if "topic" in out and not TOPIC_RE.match(out["topic"]):
            return None, {"reject": "bad topic"}
    if kind == "claim" and out.get("what") in ("dungeon", "ach") and not (out.get("dungeon") if out.get("what") == "dungeon" else out.get("ach")):
        return None, {"reject": "claim needs dungeon / ach"}
    for k in ("entrance", "graveyard"):
        if k in out and (len(out[k]) not in (2, 3) or not all(isinstance(x, NUM) and not isinstance(x, bool) for x in out[k])):
            return None, {"reject": f"bad {k}"}
    miss = [k for k in req if k not in out]
    if miss:
        return None, {"reject": f"missing {','.join(miss)}"}
    if kind == "msg" and not 1 <= out["part"] <= out["parts"] <= MSG_PARTS_MAX:    # v1.5：第几段（缺 part / parts 上面已经报了）
        return None, {"reject": "bad part"}
    if "box" in out and (len(out["box"]) != 4 or not all(isinstance(x, NUM) for x in out["box"])):
        return None, {"reject": "bad box"}
    return out, info


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 16), b""):
            h.update(b)
    return h.hexdigest()


def scan_secrets(text):
    """发布前整份扫一遍：像密钥 / 12 位账号 ID 的串 → 列出来（发布方遇到就不发）。"""
    return sorted({m.group(0)[:12] + "…" for m in _SECRET.finditer(text)})


def read_jsonl(path):
    rows, bad = [], 0
    with open(path, encoding="utf-8", errors="replace") as f:
        for ln in f:
            ln = ln.strip()
            if not ln:
                continue
            try:
                rows.append(json.loads(ln))
            except ValueError:
                bad += 1
    return rows, bad


def qa_flags(kind, row):
    """v1.1：给一行（已经过 validate_row）打质量标记，不拒行。→ 标记列表，空 = 没看出问题。
    这些标记不需要 KB；要拿 KB 核怪名、刷新点，用各队自己的工具。"""
    f = []
    if kind == "grind":
        rates = any(k in row for k in ("kills_h", "deaths_h", "pph"))
        if rates and "hours" not in row:
            f.append("no_exposure")
        elif "hours" in row and row["hours"] < LOW_HOURS:
            f.append("low_exposure")
        if not row.get("mobs"):
            f.append("empty")
        if not row.get("char_lvl"):
            f.append("char_lvl0")
        if "hours" not in row and (row.get("deaths_h") or 0) > RATE_OUTLIER_DEATHS_H:
            f.append("rate_outlier")
    elif kind == "hazards":
        if row.get("kind") == "death_hotspot":
            if not row.get("killer"):
                f.append("no_killer")
            nm = row.get("name") or ""
            if len(nm) > 40 or any(c in nm for c in ",:;"):
                f.append("free_text_name")
            if row.get("lvl_lo") == 0:
                f.append("lvl0")
    elif kind == "quest_outcomes":
        if "tries" not in row and "done" not in row:
            f.append("verdict_only")
        if row.get("abandoned") and "dropped" not in row and "failed" not in row:
            f.append("abandon_unsplit")          # v1.2：放弃没分原因，可能大多是腾日志
    elif kind == "zone_yield":
        if row.get("hours", 0) < 1:
            f.append("low_exposure")
    return f
