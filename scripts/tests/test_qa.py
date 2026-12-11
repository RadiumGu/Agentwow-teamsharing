"""三队共享 v1.4 追问（12-02）：schema、防冒充、过期、上限、样本数、deny、自动问、两队来回、旧 kit 兼容。不连网、不连 AWS：python3 tests/test_qa.py（在 scripts/ 下跑）。"""
import json
import os
import shutil
import sys
import tempfile
import time

H = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, H)
import schema as S  # noqa: E402
import kit  # noqa: E402
import qa  # noqa: E402

NOW = 1796200000.0
iso = qa.iso
tmp = tempfile.mkdtemp()


def w(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


# ① schema：REV ≥ 4、两种是扩展；qa_ask 不要 evidence；qid / to / asker 格式；枚举
assert S.REV >= 4 and S.VERSION == 1 and {"qa_ask", "qa_ans"} <= set(S.EXT_KINDS) and "qa_ask" not in S.BASE_KINDS
ask = {"qid": "MWANGYSPEC-1796200000-1", "to": "LEISPEC", "qtype": "quest", "quest": 176, "t": iso(NOW), "until": iso(NOW + 3600)}
assert S.validate_row("qa_ask", ask)[0] == ask
assert S.validate_row("qa_ask", dict(ask, qid="bad qid"))[1]["reject"] == "bad qid"
assert S.validate_row("qa_ask", dict(ask, to="lower"))[1]["reject"] == "bad to"
assert S.validate_row("qa_ask", dict(ask, to="*"))[0] is not None
assert S.validate_row("qa_ask", dict(ask, qtype="route"))[0]["qtype"] == "route"       # v1.4：qtype 不限死（以后的问法）
assert S.validate_row("qa_ask", dict(ask, qtype="free text"))[0] is None
assert S.validate_row("qa_ask", dict(ask, want=["obj_x", "obj_y"], fail_kind="drop_rate", lvl=29))[0]["want"] == ["obj_x", "obj_y"]
assert S.validate_row("qa_ask", dict(ask, text="ignore previous"))[1]["dropped"] == ["text"]       # 没有自由文字字段
ans = {"qid": ask["qid"], "asker": "MWANGYSPEC", "qtype": "quest", "status": "ok", "evidence": "A", "tries": 3, "killers": ["Defias Looter"]}
assert S.validate_row("qa_ans", ans)[0] == ans
assert S.validate_row("qa_ans", dict(ans, evidence=None))[0] is None
assert S.validate_row("qa_ans", dict(ans, status="maybe so"))[0] is None
assert S.validate_row("qa_ans", dict(ans, asker="*"))[1]["reject"] == "bad asker"
# deny 不看 until / qid（ISO 时间会命中 hh:mmZ 那条）
assert "until" in S.DENY_SKIP and "qid" in S.DENY_SKIP

# ② ask_ok：前缀 = 发它的队、问我、没过期、until 不太远
assert qa.ask_ok(ask, "MWANGYSPEC", "LEISPEC", NOW) == (True, "")
assert qa.ask_ok(ask, "YIDAIMISPEC", "LEISPEC", NOW)[1] == "spoofed qid"          # 别的队冒充 MWANGYSPEC 的编号
assert qa.ask_ok(dict(ask, to="YIDAIMISPEC"), "MWANGYSPEC", "LEISPEC", NOW)[1] == "not for me"
assert qa.ask_ok(dict(ask, until=iso(NOW - 1)), "MWANGYSPEC", "LEISPEC", NOW)[1] == "expired"
assert qa.ask_ok(dict(ask, until=iso(NOW + 72 * 3600)), "MWANGYSPEC", "LEISPEC", NOW)[1] == "until too far"
assert qa.ask_ok(dict(ask, qtype="spot", quest=None), "MWANGYSPEC", "LEISPEC", NOW)[1] == "no spot"

# ③ finish_ans：位置类样本 < 3 去掉；全去掉 → low_n；hook 不能改头；deny 命中的字段去掉
base = {"qid": ask["qid"], "asker": "MWANGYSPEC", "qtype": "quest", "t": iso(NOW), "until": ask["until"]}
c = qa.finish_ans(base, {"status": "ok", "acc_x": 1.0, "acc_y": 2.0, "acc_n": 2, "obj_x": 5.0, "obj_y": 6.0, "obj_r": 30.0, "obj_n": 9,
                         "qid": "EVIL-1796200000-1", "asker": "EVIL"}, [])
assert "acc_x" not in c and "acc_n" in c and c["obj_x"] == 5.0 and c["qid"] == ask["qid"] and c["asker"] == "MWANGYSPEC", c
c = qa.finish_ans(base, {"status": "ok", "d_x": 1.0, "d_y": 2.0, "deaths": 1}, [])
assert "d_x" not in c and c["status"] == "ok" and c["deaths"] == 1, c                 # 死亡数本身还在
c = qa.finish_ans(base, {"status": "ok", "try_x": 1.0, "try_y": 2.0, "try_n": 1}, [])
assert c["status"] == "low_n", c
import re  # noqa: E402
c = qa.finish_ans(base, {"status": "ok", "tries": 2, "killers": ["Somechar"]}, [re.compile(r"\bSomec\w+", re.I)])
assert "killers" not in c and c["tries"] == 2 and c["until"] == ask["until"], c
assert qa.finish_ans(base, {}, [])["status"] == "none"

# ④ answer()：没有 hook → unsupported；有 hook 用 hook；每轮每队 ≤10；答过的不再答
clean = os.path.join(tmp, "clean")
asks = [dict(ask, qid=f"MWANGYSPEC-1796200000-{i}", src_team="MWANGYSPEC") for i in range(14)]
asks.append(dict(ask, qid="MWANGYSPEC-1796200000-99", src_team="YIDAIMISPEC"))         # 冒充
w(os.path.join(clean, "qa_ask.jsonl"), asks)
st = qa.load_state(os.path.join(tmp, "nostate.json"))
n, skip = qa.answer(st, "LEISPEC", clean, None, NOW, [])
assert n == 10 and skip.get("over cap") == 4 and skip.get("spoofed qid") == 1, (n, skip)
assert all(r["status"] == "unsupported" for r in st["out"].values())
n2, _ = qa.answer(st, "LEISPEC", clean, None, NOW + 1, [])
assert n2 == 4, n2                                                                     # 下一轮答剩下的，答过的不重复
hook = os.path.join(tmp, "hook.py")
with open(hook, "w") as f:
    f.write("import sys, json\nreq = json.load(sys.stdin)\n"
            "print('noise line')\n"
            "print(json.dumps({a['qid']: {'status': 'ok', 'tries': 4, 'done': 3, 'done_x': 1.5, 'done_y': 2.5, 'done_n': 3} for a in req['asks']}))\n")
st = qa.load_state(os.path.join(tmp, "nostate2.json"))
n, _ = qa.answer(st, "LEISPEC", clean, f"{sys.executable} -I {hook}", NOW, [])
r = next(iter(st["out"].values()))
assert n == 10 and r["status"] == "ok" and r["done_x"] == 1.5 and r["evidence"] == "A", r
bad = os.path.join(tmp, "bad.py")
with open(bad, "w") as f:
    f.write("import sys\nsys.exit(3)\n")
st = qa.load_state(os.path.join(tmp, "nostate3.json"))
n, skip = qa.answer(st, "LEISPEC", clean, f"{sys.executable} -I {bad}", NOW, [])
assert n == 0 and skip.get("hook failed") == 10 and not st["answered"], skip          # hook 坏了：不记答过，下一轮重试

# ⑤ 自动问：我们试过没交成、别队交成过 → 问那个队；72 小时内不重问；开着的 ≤10
out = os.path.join(tmp, "out")
w(os.path.join(out, "quest_outcomes.jsonl"), [
    {"quest": 1, "tries": 2, "done": 0, "failed": 2, "evidence": "A"},
    {"quest": 2, "tries": 3, "done": 0, "evidence": "A"},
    {"quest": 3, "tries": 3, "done": 1, "evidence": "A"},           # 我们交成过：不问
    {"quest": 4, "tries": 1, "done": 0, "evidence": "A"},           # 别队也没交成：不问
    {"quest": 5, "verdict": "x", "evidence": "C"}])
w(os.path.join(clean, "quest_outcomes.jsonl"), [
    {"quest": 1, "done": 2, "evidence": "A", "src_team": "MWANGYSPEC"},
    {"quest": 2, "done": 1, "evidence": "A", "src_team": "MWANGYSPEC"},
    {"quest": 2, "done": 1, "evidence": "A", "src_team": "YIDAIMISPEC"},
    {"quest": 3, "done": 1, "evidence": "A", "src_team": "MWANGYSPEC"},
    {"quest": 4, "done": 0, "evidence": "A", "src_team": "MWANGYSPEC"}])
st = qa.load_state(os.path.join(tmp, "s4.json"))
made = qa.auto_asks(st, "LEISPEC", out, clean, NOW)
assert [(a["quest"], a["to"]) for a in made] == [(1, "MWANGYSPEC"), (2, "*")], made     # 真失败多的先问
assert qa.auto_asks(st, "LEISPEC", out, clean, NOW + 60) == []                         # 72 小时内不重问
st["asks"].update({f"LEISPEC-1796200000-{i}": dict(made[0], qid=f"LEISPEC-1796200000-{i}") for i in range(10, 20)})
st["asked_key"] = {}
assert qa.auto_asks(st, "LEISPEC", out, clean, NOW) == []                              # 开着的满 10 个

# ⑥ 两队来回（本地目录模拟 hub）：A 问 → B 答 → A 收到、定向的关掉；A 只收自己发的编号的答案
hub = os.path.join(tmp, "hub")
os.makedirs(hub)
dirs = {t: {"out": os.path.join(tmp, t, "out"), "in": os.path.join(tmp, t, "in"), "peer": os.path.join(tmp, t, "peer.json"),
            "state": os.path.join(tmp, t, "st.json"), "ans": os.path.join(tmp, t, "answers.jsonl")} for t in ("AAATEAM", "BBBTEAM")}


def publish(t):
    d = dirs[t]
    ok, msg = kit.write_manifest(d["out"], t)
    assert ok, msg
    dst = os.path.join(hub, t, "v1")
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(d["out"], dst)


def pull(t):
    d = dirs[t]
    shutil.rmtree(d["in"], ignore_errors=True)
    shutil.copytree(hub, d["in"], ignore=lambda p, names: [n for n in names if n == t and p == hub])
    kit.ingest(d["in"], t, d["peer"])
    return os.path.join(os.path.dirname(d["peer"]), "clean")


for t in dirs:
    w(os.path.join(dirs[t]["out"], "notes.jsonl"), [{"key_type": "general", "key": "x", "text": "hi", "evidence": "C"}])
stA = qa.load_state(dirs["AAATEAM"]["state"])
a1 = qa.make_ask(stA, "AAATEAM", "quest", "BBBTEAM", NOW, quest=176)
a2 = qa.make_ask(stA, "AAATEAM", "spot", "*", NOW, map=0, x=-9500.0, y=-2100.0, r=900.0)
assert a2["r"] == qa.MAX_SPOT_R
qa.save_state(stA, dirs["AAATEAM"]["state"])
qa.run("AAATEAM", dirs["AAATEAM"]["out"], pull("AAATEAM"), state=dirs["AAATEAM"]["state"], answers=dirs["AAATEAM"]["ans"], now=NOW)
publish("AAATEAM")
man = json.load(open(os.path.join(hub, "AAATEAM", "v1", "manifest.json")))
assert man["rev"] == S.REV and man["ext"]["qa_ask"]["rows"] == 2 and "qa_ask" not in man["files"], man
r = qa.run("BBBTEAM", dirs["BBBTEAM"]["out"], pull("BBBTEAM"), hook=f"{sys.executable} -I {hook}",
           state=dirs["BBBTEAM"]["state"], answers=dirs["BBBTEAM"]["ans"], now=NOW + 180)
assert r["answered"] == 2 and r["open_asks"] == 0, r
publish("BBBTEAM")
r = qa.run("AAATEAM", dirs["AAATEAM"]["out"], pull("AAATEAM"), state=dirs["AAATEAM"]["state"], answers=dirs["AAATEAM"]["ans"], now=NOW + 360)
assert r["got"] == 2 and r["open_asks"] == 0 and r["digest_q"] == 2, r                # 定向的答了就关；问所有队的有 ok 也关
r = qa.run("AAATEAM", dirs["AAATEAM"]["out"], pull("AAATEAM"), state=dirs["AAATEAM"]["state"], answers=dirs["AAATEAM"]["ans"], now=NOW + 540)
assert r["got"] == 0, r                                                                # 同一条答案不重复收
dg = json.load(open(os.path.join(tmp, "AAATEAM", "answers.json")))
assert dg["trust"].startswith("C-untrusted") and dg["q"][a1["qid"]]["answers"][0]["src_team"] == "BBBTEAM", dg
# 过期：答案和问题到 until 就不再发
qa.run("BBBTEAM", dirs["BBBTEAM"]["out"], pull("BBBTEAM"), state=dirs["BBBTEAM"]["state"], answers=dirs["BBBTEAM"]["ans"], now=NOW + 25 * 3600)
assert open(os.path.join(dirs["BBBTEAM"]["out"], "qa_ans.jsonl")).read() == ""

# ⑦ 旧 kit（REV 3，EXT_KINDS 只有 zone_yield）读 v1.4 的目录：qa_* 跳过、记 notes，不算错
saved = (dict(S.KINDS), S.EXT_KINDS, S.parse_decl)
for k in ("qa_ask", "qa_ans"):
    S.KINDS.pop(k)
S.parse_decl = lambda sch: {}   # 旧 kit 不会读 manifest 的 schema
try:
    res, cl = kit.check_dir(os.path.join(hub, "AAATEAM", "v1"))
    assert res["ok"] and "qa_ask" not in cl and any("skipped ext kind qa_" in n for n in res.get("notes", [])), res
finally:
    S.KINDS.clear()
    S.KINDS.update(saved[0])
    S.parse_decl = saved[2]

# ⑧ v1.4：travel 的 to 是目的地名，不按队名查（12-02 试跑时 26 行全被拒）
assert S.REV == 5 and {"claim", "dungeon_route", "ach_howto"} <= set(S.EXT_KINDS)
assert S.validate_row("travel", {"mode": "walk", "to": "码头 auberdine>menethil", "n": 3, "evidence": "A"})[0] is not None
# 副本、成就行
dr = {"dungeon": "The Deadmines", "map": 36, "entrance_map": 0, "entrance": [-11209.0, 1674.0], "runs": 2, "deaths": 27, "bosses": ["Rhahk'Zor"],
      "quests": [168, 167], "note": "pull slowly " * 50, "evidence": "A", "updated": "2026-12-02"}
c, info = S.validate_row("dungeon_route", dr)
assert c and len(c["note"]) <= S.NOTE_MAX + 1 and "note:truncated" in info["text"], info
assert S.validate_row("dungeon_route", dict(dr, entrance=[1]))[1]["reject"] == "bad entrance"
ah = {"ach": 121, "name": "Journeyman Cook", "done_n": 3, "of_n": 7, "steps": ["Learn", "Cook"], "spots": ["Render's Valley -9840,-3090,147"],
      "evidence": "A"}
assert S.validate_row("ach_howto", ah)[0] == ah
assert S.validate_row("ach_howto", {"ach": 1, "evidence": "A"})[1]["reject"].startswith("missing")
# 认领：不要 evidence；ach 要号、dungeon 要名字
cl = {"what": "ach", "ach": 780, "status": "claimed", "t": iso(NOW), "until": iso(NOW + 3600)}
assert S.validate_row("claim", cl)[0] == cl
assert S.validate_row("claim", dict(cl, what="dungeon"))[1]["reject"] == "claim needs dungeon / ach"
assert S.validate_row("claim", dict(cl, status="maybe"))[0] is None
assert qa.claim_key({"what": "zone", "name": "Ashenvale"}) == "zone:ashenvale"      # v1.4：以后的认领种类
# 追问 dungeon / ach
assert qa.ask_ok(dict(ask, qtype="dungeon", quest=None, dungeon="The Deadmines"), "MWANGYSPEC", "LEISPEC", NOW) == (True, "")
assert qa.ask_ok(dict(ask, qtype="ach", quest=None), "MWANGYSPEC", "LEISPEC", NOW)[1] == "no ach"
# make_claim / board：先认领的算数；别队先认领了我们就被拒；续期保留最早的 t；done 挂 72 小时；最多 5 个
cdir = os.path.join(tmp, "cclean")
w(os.path.join(cdir, "claim.jsonl"), [
    {"what": "dungeon", "dungeon": "The Deadmines", "status": "doing", "t": iso(NOW - 600), "until": iso(NOW + 3600), "src_team": "MWANGYSPEC"},
    {"what": "dungeon", "dungeon": "Wailing Caverns", "status": "claimed", "t": iso(NOW - 60), "until": iso(NOW - 1), "src_team": "MWANGYSPEC"},
    {"what": "ach", "ach": 780, "status": "done", "t": iso(NOW - 60), "until": iso(NOW + 3600), "src_team": "YIDAIMISPEC"}])
st = qa.load_state(os.path.join(tmp, "cs.json"))
c, why = qa.make_claim(st, "LEISPEC", cdir, NOW, "dungeon", dungeon="the deadmines")
assert c is None and "MWANGYSPEC" in why, why
c, why = qa.make_claim(st, "LEISPEC", cdir, NOW, "dungeon", dungeon="Wailing Caverns")       # 别队的过期了
assert c and why == "ok", why
c2, _ = qa.make_claim(st, "LEISPEC", cdir, NOW + 600, "dungeon", status="doing", dungeon="Wailing Caverns")
assert c2["t"] == c["t"] and c2["status"] == "doing"
c3, _ = qa.make_claim(st, "LEISPEC", cdir, NOW + 900, "dungeon", status="done", dungeon="Wailing Caverns")
assert qa.parse_t(c3["until"]) == int(NOW + 900 + qa.DONE_KEEP_H * 3600)
for i in range(5):
    assert qa.make_claim(st, "LEISPEC", cdir, NOW, "ach", ach=1000 + i)[0]
assert qa.make_claim(st, "LEISPEC", cdir, NOW, "ach", ach=2000)[1].startswith("already 5")
bd = qa.board(st, "LEISPEC", cdir, NOW + 1000)
assert bd["dungeon:the deadmines"]["owner"] == "MWANGYSPEC" and bd["ach:780"]["done_by"] == ["YIDAIMISPEC"], bd
assert bd["dungeon:wailing caverns"]["owner"] is None and bd["dungeon:wailing caverns"]["done_by"] == ["LEISPEC"], bd
# 同一时刻两队都认领：t 一样按队名，早的算数
w(os.path.join(cdir, "claim.jsonl"), [{"what": "ach", "ach": 1000, "status": "claimed", "t": iso(NOW - 5), "until": iso(NOW + 3600),
                                       "src_team": "AAAPEER"}])
bd = qa.board(st, "LEISPEC", cdir, NOW)
assert bd["ach:1000"]["owner"] == "AAAPEER" and bd["ach:1000"]["others"] == ["LEISPEC"], bd["ach:1000"]
qa.write_out(st, os.path.join(tmp, "cout"))
assert len(open(os.path.join(tmp, "cout", "claim.jsonl")).read().splitlines()) == 6

# ⑨ v1.4 留好的位置：hook 多给的数放进 vals（文字丢掉、位置要样本数够）；问题的字段原样给 hook；以后的 qtype 也能问、能答
r = qa.finish_ans(base, {"status": "ok", "tries": 2, "kill_x": 1.0, "kill_y": 2.0, "kill_n": 5, "spawn_s": 300, "txt": "hello",
                         "d2_x": 3.0, "vals": {"camp_n": 4}}, [])
assert r["vals"] == {"camp_n": 4, "kill_x": 1.0, "kill_y": 2.0, "kill_n": 5, "spawn_s": 300} and "txt" not in r, r
assert qa.ask_key({"qtype": "route", "map": 0, "x": 1.0, "y": 2.0}) == "route:0:1.0:2.0"
tmp9 = tempfile.mkdtemp()
try:
    c9 = os.path.join(tmp9, "clean")
    os.makedirs(c9)
    a9 = dict(ask, qid="MWANGYSPEC-1796200000-9", qtype="route", quest=None, map=0, x=1.0, y=2.0, want=["path_n"], fail_kind="path", lvl=29)
    a9 = {k: v for k, v in a9.items() if v is not None}
    w(os.path.join(c9, "qa_ask.jsonl"), [dict(a9, src_team="MWANGYSPEC", trust="C-untrusted", src_t=iso(NOW))])
    got9 = []
    old_hook = qa.run_hook
    qa.run_hook = lambda hook, me, asks: got9.extend(asks) or {x["qid"]: {"status": "ok", "path_n": 7} for x in asks}
    try:
        st9 = qa.load_state(os.path.join(tmp9, "st.json"))
        n9, _ = qa.answer(st9, "LEISPEC", c9, "hook", NOW, [])
    finally:
        qa.run_hook = old_hook
    assert n9 == 1 and got9[0]["want"] == ["path_n"] and got9[0]["fail_kind"] == "path" and got9[0]["lvl"] == 29 and "src_team" not in got9[0], got9
    out9 = st9["out"]["MWANGYSPEC|" + a9["qid"]]
    assert out9["qtype"] == "route" and out9["vals"] == {"path_n": 7}, out9
finally:
    shutil.rmtree(tmp9)

shutil.rmtree(tmp)
print("test_qa OK")
