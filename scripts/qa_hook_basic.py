"""三队共享 v1.4.1：现成的答题 hook，只用标准库。不用写代码：share_sync.sh 的 QA_HOOK 指向它就行（systemd/agw-share.service.d/v14.conf 里已经写好）。

qa.py 每轮把别队问我们的题交给它（stdin 一个 JSON：{"team": 我们, "asks": [...]}），它只读我们自己要发布的目录（OUT）里的 <种类>.jsonl，
按编号回数字（stdout 最后一行 {qid: 字段}）。读的是要发出去的同一批数据，所以答案里不会有 OUT 里没有的东西。

  quest：quest_outcomes 里这个任务的 tries / done / dropped / failed / lvl_done / window_d（abandoned 放进 vals）。没有这个任务、或者只有结论没有数 → none。
  spot：hazards 里和问的圆（map、x、y、r）挨着的点（中心距离 ≤ 问的 r + 那个点自己的 r）：
        death_hotspot 的 deaths 加总、前 3 个 killer、杀手等级范围；no_path 的卡住次数 n 加总 → stuck_n。一个都没有 → none。
  dungeon：dungeon_route 里这个副本的 runs / minutes / deaths / wipes；没有这一行就按 dungeons（一趟一行）算：
        runs 趟数、done_n 清完的趟数、deaths / wipes 加总、minutes 中位数。
  ach：ach_howto 里这个成就（按 ach 号或名字）的 done_n、minutes（of_n 放进 vals）。done_n 是 0 → none。
  别的 qtype → unsupported（以后的问法）。一题出错只影响这一题（refused）。
不发位置：acc_* / done_* / obj_* / try_* / d_* 都不写，所以「位置类样本 ≥ 3」「最近 1 小时的位置别发」两条规矩都碰不上。
fail_kind 是文字，qa_ans 里没有这个字段（qa.py 会丢掉）：问的一方看我们 quest_outcomes 里的 fail_kind。
evidence 取用到的行里最弱的（C 比 B 弱，B 比 A 弱）；window_d 取最大的。

  echo '{"team":"X","asks":[{"qid":"LEISPEC-1796136589-1","qtype":"quest","quest":176}]}' | python3 -I qa_hook_basic.py [--out OUT]
      # OUT：--out，或者环境变量 OUT（share_sync.sh 会 export），都没有就用 ~/agw-share/out/v1
  python3 -I qa_hook_basic.py --forget-unsupported [--state ~/agw-share/qa_state.json]
      # 升级用，只跑一次（先停定时器）：以前没配 hook、已经答成 unsupported 的、还没过期的问题，从 qa_state.json 里忘掉，
      # 下一轮 qa.py 用这个 hook 重新答。只改 answered / out 两项，别的不动；改之前备份成 qa_state.json.bak-<时间>。
"""
import argparse
import json
import math
import os
import shutil
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import schema as S  # noqa: E402
import qa  # noqa: E402  （parse_t：和 qa.py 同一套时间格式）

EV_RANK = {"A": 0, "B": 1, "C": 2}
TOP_KILLERS = 3


def load(out, kind):
    """OUT/<种类>.jsonl 里合格的行（和 kit.py manifest 发出去的一样清洗过）；没有文件 → []。"""
    p = os.path.join(out, f"{kind}.jsonl")
    if not os.path.exists(p):
        return []
    rows = []
    for r in S.read_jsonl(p)[0]:
        c, _ = S.validate_row(kind, r)
        if c is not None:
            rows.append(c)
    return rows


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def weakest(rows, default="A"):
    evs = [r.get("evidence") for r in rows if r.get("evidence") in EV_RANK]
    return max(evs, key=EV_RANK.get) if evs else default


def _win(rows):
    ws = [r["window_d"] for r in rows if isinstance(r.get("window_d"), int) and not isinstance(r.get("window_d"), bool)]
    return {"window_d": max(ws)} if ws else {}


def _name(s):
    s = str(s or "").strip().lower()
    return s[4:] if s.startswith("the ") else s


def quest_ans(a, data):
    q = a.get("quest")
    if not (isinstance(q, int) and not isinstance(q, bool) and q > 0):
        return {"status": "refused"}
    hit = [r for r in data("quest_outcomes") if r.get("quest") == q]
    hit = [r for r in hit if _num(r.get("tries")) or _num(r.get("done"))]
    if not hit:
        return {"status": "none", "quest": q}
    r = max(hit, key=lambda r: (r.get("tries") or 0, r.get("last_t") or ""))
    out = {"status": "ok", "quest": q, "evidence": r.get("evidence") or "A"}
    for k in ("tries", "done", "dropped", "failed", "lvl_done", "window_d"):
        if _num(r.get(k)):
            out[k] = r[k]
    if _num(r.get("abandoned")):
        out["vals"] = {"abandoned": r["abandoned"]}
    return out


def spot_ans(a, data):
    mp, x, y = a.get("map"), a.get("x"), a.get("y")
    if not (_num(mp) and _num(x) and _num(y)):
        return {"status": "refused"}
    r = float(a.get("r") or 100) if _num(a.get("r")) else 100.0
    near = [h for h in data("hazards") if h.get("map") == mp and _num(h.get("x")) and _num(h.get("y"))
            and math.hypot(h["x"] - x, h["y"] - y) <= r + (h["r"] if _num(h.get("r")) else 0)]
    hot = [h for h in near if h.get("kind") == "death_hotspot"]
    stuck = [h for h in near if h.get("kind") == "no_path"]
    if not hot and not stuck:
        return {"status": "none"}
    out = {"status": "ok", "evidence": weakest(hot + stuck), "deaths": sum(int(h.get("deaths") or 0) for h in hot)}
    out.update(_win(hot + stuck))
    kc = {}
    for h in hot:
        if h.get("killer"):
            kc[h["killer"]] = kc.get(h["killer"], 0) + int(h.get("deaths") or 0)
    if kc:
        out["killers"] = [k for k, _ in sorted(kc.items(), key=lambda kv: (-kv[1], kv[0]))[:TOP_KILLERS]]
    lo = [h["killer_lvl_lo"] for h in hot if _num(h.get("killer_lvl_lo"))]
    hi = [h["killer_lvl_hi"] for h in hot if _num(h.get("killer_lvl_hi"))]
    if lo and hi:
        out["killer_lvl_lo"], out["killer_lvl_hi"] = int(min(lo)), int(max(hi))
    if stuck:
        out["stuck_n"] = sum(int(h.get("n") or 0) for h in stuck)
    out["vals"] = {"hotspots_n": len(hot), "no_path_n": len(stuck)}
    return out


def dungeon_ans(a, data):
    nm = _name(a.get("dungeon"))
    if not nm:
        return {"status": "refused"}
    route = next((r for r in data("dungeon_route") if _name(r.get("dungeon")) == nm), None)
    if route and (route.get("runs") or 0) > 0:
        out = {"status": "ok", "dungeon": route["dungeon"], "runs": route["runs"], "evidence": route.get("evidence") or "C"}
        for k in ("minutes", "deaths", "wipes"):
            if _num(route.get(k)):
                out[k] = route[k]
        out.update(_win([route]))
        return out
    runs = [r for r in data("dungeons") if _name(r.get("dungeon")) == nm]
    if not runs:
        return {"status": "none", "dungeon": a.get("dungeon")}
    out = {"status": "ok", "dungeon": runs[0]["dungeon"], "runs": len(runs), "done_n": sum(1 for r in runs if r.get("cleared") is True),
           "evidence": weakest(runs, "C")}
    for k in ("deaths", "wipes"):
        v = [r[k] for r in runs if _num(r.get(k))]
        if v:
            out[k] = int(sum(v))
    m = [r["minutes"] for r in runs if _num(r.get("minutes"))]
    if m:
        out["minutes"] = round(statistics.median(m), 1)
    return out


def ach_ans(a, data):
    ach, nm = a.get("ach"), str(a.get("name") or "").strip().lower()
    r = next((x for x in data("ach_howto") if (ach and x.get("ach") == ach) or (nm and str(x.get("name") or "").strip().lower() == nm)), None)
    if not r:
        return {"status": "none", "ach": ach, "name": a.get("name")}
    out = {"status": "ok" if (r.get("done_n") or 0) > 0 else "none", "name": r.get("name"), "done_n": r.get("done_n") or 0,
           "evidence": r.get("evidence") or "A"}
    if _num(r.get("ach")):
        out["ach"] = r["ach"]
    if _num(r.get("minutes")):
        out["minutes"] = r["minutes"]
    if _num(r.get("of_n")):
        out["vals"] = {"of_n": r["of_n"]}
    return out


ANSWER = {"quest": quest_ans, "spot": spot_ans, "dungeon": dungeon_ans, "ach": ach_ans}


def answer_all(req, out_dir):
    cache = {}

    def data(kind):
        if kind not in cache:
            cache[kind] = load(out_dir, kind)
        return cache[kind]

    res = {}
    for a in (req.get("asks") or []) if isinstance(req, dict) else []:
        if not isinstance(a, dict) or not isinstance(a.get("qid"), str):
            continue
        fn = ANSWER.get(a.get("qtype"))
        try:
            res[a["qid"]] = fn(a, data) if fn else {"status": "unsupported"}
        except Exception as e:  # noqa: BLE001  一题坏了不连累别的题
            print(f"qa_hook_basic {a.get('qid')}: {e!r}"[:200], file=sys.stderr)
            res[a["qid"]] = {"status": "refused"}
    return {k: {f: v for f, v in x.items() if v is not None} for k, x in res.items()}


def forget_unsupported(state_path, now=None):
    """qa_state.json 里答成 unsupported、还没过期的 → 从 answered / out 里去掉（下一轮重新答）。→ 去掉了几条。"""
    now = time.time() if now is None else now
    try:
        with open(state_path, encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        return 0
    out = st.get("out") if isinstance(st.get("out"), dict) else {}
    keys = []
    for k, r in out.items():
        if isinstance(r, dict) and r.get("status") == "unsupported" and (qa.parse_t(r.get("until")) or 0) > now:
            keys.append(k)
    if not keys:
        return 0
    shutil.copy2(state_path, state_path + ".bak-" + time.strftime("%Y%m%dT%H%M%S", time.gmtime(now)))
    for k in keys:
        out.pop(k, None)
        (st.get("answered") or {}).pop(k, None)
    with open(state_path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(state_path + ".tmp", state_path)
    return len(keys)


def main(argv=None):
    ap = argparse.ArgumentParser(description="三队共享 v1.4.1：现成的答题 hook（只读 OUT 里的 jsonl）")
    ap.add_argument("--out", default=os.environ.get("OUT") or os.path.expanduser("~/agw-share/out/v1"))
    ap.add_argument("--forget-unsupported", action="store_true", help="升级时跑一次：忘掉以前答成 unsupported 的，下一轮重新答")
    ap.add_argument("--state", default=os.environ.get("QA_STATE") or os.path.expanduser("~/agw-share/qa_state.json"))
    a = ap.parse_args(argv)
    if a.forget_unsupported:
        print(f"forgot {forget_unsupported(a.state)} unsupported answer(s); the next share_sync round answers them again")
        return 0
    try:
        req = json.load(sys.stdin)
    except ValueError:
        req = {}
    print(json.dumps(answer_all(req, a.out), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
