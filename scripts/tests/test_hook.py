"""三队共享 v1.4.1：现成的答题 hook（qa_hook_basic.py）。不连网、不连 AWS、不碰 ~/agw-share：python3 tests/test_hook.py（在 scripts/ 下跑）。
quest / spot / dungeon / ach 的答案、别的 qtype、坏的问题、OUT 从哪来、不发位置、和 qa.py 接起来（finish_ans 收得下、deny 清单照样管）、--forget-unsupported。"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

H = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, H)
import schema as S  # noqa: E402
import qa  # noqa: E402
import qa_hook_basic as B  # noqa: E402

NOW = 1796900000.0
HOOK = os.path.join(H, "qa_hook_basic.py")
POS = {k for g in S.QA_POS_GROUPS.values() for k in g[:-1]}


def w(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


def run(asks, out, env_out=True, args=()):
    env = dict(os.environ, OUT=out) if env_out else {k: v for k, v in os.environ.items() if k != "OUT"}
    p = subprocess.run([sys.executable, "-I", HOOK, *args], input=json.dumps({"team": "BBBTEAM", "asks": asks}), capture_output=True,
                       text=True, timeout=60, env=env)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout.strip().splitlines()[-1])


tmp = tempfile.mkdtemp()
try:
    out = os.path.join(tmp, "out", "v1")
    w(os.path.join(out, "quest_outcomes.jsonl"), [
        {"quest": 176, "title": "Wanted", "tries": 5, "done": 4, "abandoned": 1, "dropped": 1, "failed": 0, "lvl_done": 12, "window_d": 14,
         "fail_kind": "elite", "evidence": "A", "char": "SomeChar"},
        {"quest": 177, "verdict": "skip", "evidence": "C"},                                   # 只有结论：none
        {"quest": "bad", "evidence": "A"}])                                                    # 不合格的行不用
    w(os.path.join(out, "hazards.jsonl"), [
        {"kind": "death_hotspot", "map": 0, "x": 100, "y": 100, "r": 50, "deaths": 6, "killer": "Defias Pillager", "killer_lvl_lo": 18,
         "killer_lvl_hi": 19, "window_d": 7, "evidence": "A"},
        {"kind": "death_hotspot", "map": 0, "x": 180, "y": 100, "r": 30, "deaths": 3, "killer": "Murloc Raider", "killer_lvl_lo": 15,
         "killer_lvl_hi": 16, "window_d": 14, "evidence": "B"},
        {"kind": "death_hotspot", "map": 0, "x": 120, "y": 90, "r": 20, "deaths": 2, "killer": "Defias Pillager", "evidence": "A"},
        {"kind": "no_path", "map": 0, "x": 90, "y": 110, "r": 25, "n": 7, "chars": 2, "evidence": "A"},
        {"kind": "death_hotspot", "map": 1, "x": 100, "y": 100, "r": 50, "deaths": 40, "killer": "Other Map", "evidence": "A"},  # 别的地图
        {"kind": "death_hotspot", "map": 0, "x": 900, "y": 900, "r": 50, "deaths": 9, "killer": "Far Away", "evidence": "A"},    # 太远
        {"kind": "nogo", "map": 0, "box": [0, 200, 0, 200], "evidence": "A"}])                                                   # 框不算
    w(os.path.join(out, "dungeon_route.jsonl"), [
        {"dungeon": "The Deadmines", "runs": 2, "minutes": 95.5, "deaths": 27, "wipes": 3, "evidence": "A"},
        {"dungeon": "Shadowfang Keep", "runs": 0, "evidence": "C"}])
    w(os.path.join(out, "dungeons.jsonl"), [
        {"dungeon": "The Stockade", "date": "2026-12-01", "minutes": 40, "deaths": 10, "wipes": 1, "cleared": False, "evidence": "A"},
        {"dungeon": "The Stockade", "date": "2026-12-02", "minutes": 30, "deaths": 0, "cleared": True, "evidence": "A"},
        {"dungeon": "Stockade", "date": "2026-12-03", "minutes": 20, "deaths": 0, "wipes": 0, "cleared": True, "evidence": "C"}])
    w(os.path.join(out, "ach_howto.jsonl"), [
        {"ach": 121, "name": "Journeyman Cook", "done_n": 3, "of_n": 5, "minutes": 12, "evidence": "A"},
        {"ach": 122, "name": "Expert Cook", "done_n": 0, "evidence": "C"}])

    def ask(i, qtype, **kw):
        return dict({"qid": f"AAATEAM-1796900000-{i}", "asker": "AAATEAM", "qtype": qtype, "until": qa.iso(NOW + 3600)}, **kw)

    asks = [ask(1, "quest", quest=176), ask(2, "quest", quest=177), ask(3, "quest", quest=999),
            ask(4, "spot", map=0, x=110.0, y=100.0, r=60.0), ask(5, "spot", map=0, x=-5000.0, y=-5000.0, r=100.0),
            ask(6, "dungeon", dungeon="the deadmines"), ask(7, "dungeon", dungeon="The Stockade"), ask(8, "dungeon", dungeon="Shadowfang Keep"),
            ask(9, "dungeon", dungeon="Nowhere"), ask(10, "ach", ach=121), ask(11, "ach", name="expert cook"), ask(12, "route", map=0, x=1.0, y=2.0),
            ask(13, "spot", map="zero", x=1.0, y=2.0), ask(14, "quest", quest="176")]
    res = run(asks, out)
    q = lambda i: res[f"AAATEAM-1796900000-{i}"]  # noqa: E731
    # ① quest：数字照抄 quest_outcomes；abandoned 放进 vals；只有结论 / 没有 → none；文字（fail_kind、char）不发
    assert q(1) == {"status": "ok", "quest": 176, "evidence": "A", "tries": 5, "done": 4, "dropped": 1, "failed": 0, "lvl_done": 12,
                    "window_d": 14, "vals": {"abandoned": 1}}, q(1)
    assert q(2) == {"status": "none", "quest": 177} and q(3) == {"status": "none", "quest": 999}, (q(2), q(3))
    # ② spot：挨着的 3 个热点（中心距离 ≤ 问的 r + 热点的 r）+ 1 个卡点；别的地图、太远、框不算；killer 按死亡数排；evidence 取最弱的
    s = q(4)
    assert s["status"] == "ok" and s["deaths"] == 11 and s["killers"] == ["Defias Pillager", "Murloc Raider"], s
    assert (s["killer_lvl_lo"], s["killer_lvl_hi"], s["stuck_n"], s["evidence"], s["window_d"]) == (15, 19, 7, "B", 14), s
    assert s["vals"] == {"hotspots_n": 3, "no_path_n": 1} and not POS & set(s) and "x" not in s and "y" not in s, s
    assert q(5) == {"status": "none"}, q(5)
    # ③ dungeon：dungeon_route 有、打过 → 照抄；没有这一行就按 dungeons 一趟一行算（名字不分大小写、the 可以省）；runs 0 / 没有 → none
    assert q(6) == {"status": "ok", "dungeon": "The Deadmines", "runs": 2, "evidence": "A", "minutes": 95.5, "deaths": 27, "wipes": 3}, q(6)
    assert q(7) == {"status": "ok", "dungeon": "The Stockade", "runs": 3, "done_n": 2, "evidence": "C", "deaths": 10, "wipes": 1,
                    "minutes": 30}, q(7)
    assert q(8) == {"status": "none", "dungeon": "Shadowfang Keep"} and q(9)["status"] == "none", (q(8), q(9))
    # ④ ach：按号或名字；done_n 0 → none；of_n 放进 vals
    assert q(10) == {"status": "ok", "name": "Journeyman Cook", "done_n": 3, "evidence": "A", "ach": 121, "minutes": 12, "vals": {"of_n": 5}}, q(10)
    assert q(11)["status"] == "none" and q(11)["done_n"] == 0, q(11)
    # ⑤ 别的 qtype → unsupported；坏的问题 → refused，不连累别的题
    assert q(12) == {"status": "unsupported"} and q(13) == {"status": "refused"} and q(14) == {"status": "refused"}, (q(12), q(13), q(14))
    assert len(res) == len(asks)
    # ⑥ OUT 从哪来：--out 优先，其次环境变量 OUT；坏的 stdin → {}（退出码 0）
    assert run([ask(1, "quest", quest=176)], os.path.join(tmp, "nowhere"), args=("--out", out))["AAATEAM-1796900000-1"]["status"] == "ok"
    assert run([ask(1, "quest", quest=176)], os.path.join(tmp, "nowhere"))["AAATEAM-1796900000-1"]["status"] == "none"
    p = subprocess.run([sys.executable, "-I", HOOK, "--out", out], input="not json", capture_output=True, text=True, timeout=60)
    assert p.returncode == 0 and p.stdout.strip() == "{}", (p.returncode, p.stdout, p.stderr)

    # ⑦ 和 qa.py 接起来：answer() 用这个 hook，每条答案都过 finish_ans / validate_row；deny 清单命中的字段照样去掉
    clean = os.path.join(tmp, "clean")
    w(os.path.join(clean, "qa_ask.jsonl"), [dict({k: v for k, v in a.items() if k != "asker"}, to="BBBTEAM", t=qa.iso(NOW - 60),
                                                 src_team="AAATEAM", src_t=qa.iso(NOW - 60), trust="C-untrusted") for a in asks[:12]])
    st = qa.load_state(os.path.join(tmp, "st.json"))
    hook = f"{sys.executable} -I {HOOK} --out {out}"
    n, skip = qa.answer(st, "BBBTEAM", clean, hook, NOW, [re.compile(r"Murloc", re.I)])
    assert n == 10 and skip.get("over cap") == 2, (n, skip)                           # 每轮每个提问队最多 10 个
    got = {r["qid"]: r for r in st["out"].values()}
    assert all(S.validate_row("qa_ans", r)[0] == r for r in got.values())
    s = got["AAATEAM-1796900000-4"]
    assert s["status"] == "ok" and "killers" not in s and s["deaths"] == 11 and s["vals"]["hotspots_n"] == 3, s   # killers 里有 deny 的词：整个字段去掉
    assert got["AAATEAM-1796900000-1"]["vals"] == {"abandoned": 1} and got["AAATEAM-1796900000-1"]["evidence"] == "A"
    assert not any(POS & set(r) for r in got.values()), got
    n2, _ = qa.answer(st, "BBBTEAM", clean, hook, NOW + 180, [])
    assert n2 == 2 and got["AAATEAM-1796900000-2"]["status"] == "none"

    # ⑧ --forget-unsupported：以前答成 unsupported、没过期的忘掉（备份一份），下一轮用 hook 重新答；别的不动
    st = qa.load_state(os.path.join(tmp, "st2.json"))
    qa.answer(st, "BBBTEAM", clean, None, NOW, [])                                          # 没有 hook：全是 unsupported
    for k in list(st["out"])[:2]:
        st["out"][k] = dict(st["out"][k], until=qa.iso(NOW - 10))                           # 两条已经过期：不动
    st["out"]["X|AAATEAM-1796900000-77"] = {"qid": "AAATEAM-1796900000-77", "asker": "AAATEAM", "qtype": "quest", "status": "ok",
                                            "until": qa.iso(NOW + 3600), "evidence": "A"}
    st["answered"]["X|AAATEAM-1796900000-77"] = NOW
    sp = os.path.join(tmp, "st2.json")
    qa.save_state(st, sp)
    assert B.forget_unsupported(sp, now=NOW) == 8
    st2 = qa.load_state(sp)
    assert len(st2["out"]) == 3 and len(st2["answered"]) == 3 and "X|AAATEAM-1796900000-77" in st2["out"], st2["out"].keys()
    assert any(f.startswith("st2.json.bak-") for f in os.listdir(tmp))
    n3, _ = qa.answer(st2, "BBBTEAM", clean, hook, NOW + 1, [])                          # 忘掉的第 3–10 题 + 上一轮超了上限的第 11、12 题
    stat = {r["qid"].rsplit("-", 1)[1]: r["status"] for r in st2["out"].values()}
    assert n3 == 10 and stat == {"1": "unsupported", "2": "unsupported", "77": "ok", "3": "none", "4": "ok", "5": "none", "6": "ok",
                                 "7": "ok", "8": "none", "9": "none", "10": "ok", "11": "none", "12": "unsupported"}, stat
    assert B.forget_unsupported(os.path.join(tmp, "missing.json")) == 0
    p = subprocess.run([sys.executable, "-I", HOOK, "--forget-unsupported", "--state", os.path.join(tmp, "missing.json")],
                       capture_output=True, text=True, timeout=60)
    assert p.returncode == 0 and p.stdout.startswith("forgot 0"), (p.stdout, p.stderr)
finally:
    shutil.rmtree(tmp)
print("test_hook OK")
