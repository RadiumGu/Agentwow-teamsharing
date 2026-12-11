"""三队共享经验的小工具（v1，2026-11-29）。只用标准库 + schema.py，三队都能直接拿去用；传输用 `aws s3 sync`（见 README.md）。

  python3 kit.py manifest <目录> --team LEISPEC     # 发布前：给 <目录> 里的 <种类>.jsonl 写 manifest.json（行数、sha256）；有不合格的行或像密钥的串就不写，退出码 1
  python3 kit.py check <目录>                        # 发布前 / 收到后：按 manifest 校验一个队的目录（版本、sha256、大小、每行格式）
  python3 kit.py ingest <收件目录> --self LEISPEC --out peer_notes.json [--clean <目录>]
      # 收件目录下每个 <队名>/v1/ 校验后合成一份 peer_notes.json：每条带 src_team、trust = "C-untrusted"；不合格的整个文件或整行丢掉并计数
      # 同时按种类写清洗后的 <clean>/<种类>.jsonl（默认 peer_notes.json 旁边的 clean/），一行一条、平铺，给 peer_sql.py / DuckDB 查。
      # 只查 clean/ 下的；收件目录里的原文件没校验过，不要直接查。
  python3 kit.py qa <目录>                           # v1.1：一个队的目录（自己要发的，或收到的）每种的字段覆盖、证据级别、质量标记（schema.qa_flags）

v1.1（manifest 里 "rev": 2）：扩展种类（schema.EXT_KINDS）写在 manifest 的 "ext" 里，旧 kit 只读 "files"，不会报错。
ingest 给每行加 q_flags（有标记才加），每个队加一份 qa 汇总。
v1.4（REV 5）：manifest 写 "schema"（发了的每种的字段和类型）和 "min_rev"。读别人的：我们不认识的种类 / 字段，对方 schema 里写了类型就照收
（文字照样清洗），清洗后的写进 clean/<种类>.jsonl；没写就和以前一样跳过。这样以后加种类、加字段，装了 v1.4 的不用再装。
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import schema as S  # noqa: E402


def check_dir(d):
    """→ (结果 dict, 每种的干净行 {种类: [行]})。结果：{"ok", "team", "t", "kinds": {种类: {"rows", "rejected", "dropped", "text"}}, "errors": [...]}。"""
    res = {"ok": False, "team": None, "t": None, "kinds": {}, "errors": []}
    clean = {}
    mp = os.path.join(d, "manifest.json")
    try:
        with open(mp, encoding="utf-8") as f:
            man = json.load(f)
    except (OSError, ValueError) as e:
        res["errors"].append(f"manifest: {e!r}"[:120])
        return res, clean
    if man.get("version") != S.VERSION:
        res["errors"].append(f"version {man.get('version')!r} != {S.VERSION}")
        return res, clean
    team = man.get("team")
    if not isinstance(team, str) or not S.TEAM_RE.match(team):
        res["errors"].append("bad team")
        return res, clean
    res["team"], res["t"] = team, str(man.get("t"))[:20]
    res["rev"] = man.get("rev", 1) if isinstance(man.get("rev", 1), int) else 1
    if res["rev"] > S.REV:
        res.setdefault("notes", []).append(f"peer kit rev {res['rev']} > ours {S.REV}")
    mr = man.get("min_rev")
    if isinstance(mr, int) and not isinstance(mr, bool) and mr > S.REV:
        res.setdefault("notes", []).append(f"peer says read with kit rev >= {mr}")   # 照样读能读的部分
    decl = S.parse_decl(man.get("schema"))      # v1.4：对方声明的字段类型
    ext = man.get("ext") if isinstance(man.get("ext"), dict) else {}
    entries = [(k, m, False) for k, m in (man.get("files") or {}).items()] + [(k, m, True) for k, m in ext.items()]
    for kind, meta, in_ext in entries:
        if not isinstance(kind, str) or not S.NAME_RE.match(kind) or kind in res["kinds"] or (kind not in S.KINDS and kind not in decl):
            if in_ext:
                res.setdefault("notes", []).append(f"skipped ext kind {kind}"[:60])   # 比我们新的扩展种类、又没写类型：跳过，不算错
            else:
                res["errors"].append(f"unknown kind {kind}"[:60])
            continue
        if kind not in S.KINDS:
            res.setdefault("notes", []).append(f"ext kind {kind} via peer schema"[:60])
        p = os.path.join(d, f"{kind}.jsonl")
        try:
            size = os.path.getsize(p)
        except OSError:
            res["errors"].append(f"{kind}: missing file")
            continue
        if size > S.MAX_FILE_BYTES:
            res["errors"].append(f"{kind}: {size} bytes > {S.MAX_FILE_BYTES}")
            continue
        if S.sha256(p) != (meta or {}).get("sha256"):
            res["errors"].append(f"{kind}: sha256 mismatch")
            continue
        rows, bad = S.read_jsonl(p)
        k = {"rows": 0, "rejected": bad, "dropped": 0, "text": 0, "new_values": 0}
        good = []
        for r in rows[:S.MAX_ROWS]:
            c, info = S.validate_row(kind, r, decl.get(kind))
            if c is None:
                k["rejected"] += 1
                continue
            k["dropped"] += len(info["dropped"])
            k["text"] += len(info["text"])
            k["new_values"] += len(info.get("new_values") or [])
            good.append(c)
        k["rejected"] += max(0, len(rows) - S.MAX_ROWS)
        k["rows"] = len(good)
        res["kinds"][kind] = k
        clean[kind] = good
    res["ok"] = not res["errors"]
    return res, clean


def load_deny(path):
    """发布方自己的「不许发出去」清单：一行一个正则，# 开头是注释。例：自己的消息编号、号码、角色名。"""
    import re
    pats = []
    for ln in open(path, encoding="utf-8"):
        ln = ln.strip()
        if ln and not ln.startswith("#"):
            pats.append(re.compile(ln, re.I))
    return pats


def deny_hits(kind, rows, pats):
    """→ [(行号, 字段, 命中的字)]：文字字段（不含 S.DENY_SKIP）里命中清单的。"""
    out = []
    for i, r in enumerate(rows):
        for k, v in r.items():
            if k in S.DENY_SKIP:
                continue
            for s in (v if isinstance(v, list) else [v]):
                if isinstance(s, str):
                    for p in pats:
                        m = p.search(s)
                        if m:
                            out.append((i + 1, k, m.group(0)))
                            break
    return out


def write_manifest(d, team, deny=None, ext_auto=False):
    """发布方用：校验每个 <种类>.jsonl（不合格的行、像密钥的串、命中 deny 清单的文字都算错），全过才写 manifest.json。→ (ok, 说明)。
    v1.4：行里 schema 没有的字段，按值推出类型写进 manifest 的 schema（各队自己的导出程序多写字段不用改 schema.py）；
    ext_auto（--ext-auto / share_sync 的 EXT_AUTO=1）：目录里 schema 没有的 <种类>.jsonl 也发（名字 a-z0-9_，按值推类型，放 "ext"）；
    fields_doc.json（可选，{种类: {字段: "单位、口径"}}）写进 schema 的 doc，给别的队看字段什么意思。"""
    pats = load_deny(deny) if deny else []
    if not S.TEAM_RE.match(team or ""):
        return False, ["bad team"]
    errs, files, extra, notes = [], {}, {}, []
    new_kinds = sorted(f[:-6] for f in os.listdir(d) if f.endswith(".jsonl") and S.NAME_RE.match(f[:-6]) and f[:-6] not in S.KINDS)
    if new_kinds and not ext_auto:
        notes.append("not published (not in schema.py; use --ext-auto): " + ", ".join(new_kinds[:5]))
    for kind in list(S.KINDS) + (new_kinds[:S.DECL_MAX_KINDS] if ext_auto else []):
        p = os.path.join(d, f"{kind}.jsonl")
        if not os.path.exists(p):
            continue
        text = open(p, encoding="utf-8").read()
        sec = S.scan_secrets(text)
        if sec:
            errs.append(f"{kind}: secret-like strings {sec[:3]}")
        rows, bad = S.read_jsonl(p)
        extra[kind] = S.infer_fields(rows, S.KINDS.get(kind))
        decl = ({k: S.TYPE_NAMES[t] for k, t in extra[kind].items()}, ())
        rej = bad + sum(1 for r in rows if S.validate_row(kind, r, decl)[0] is None)
        if rej:
            errs.append(f"{kind}: {rej} invalid rows")
        hits = deny_hits(kind, rows, pats) if pats else []
        if hits:
            errs.append(f"{kind}: {len(hits)} rows match the deny list, e.g. " + ", ".join(f"row {i} {k}: {w!r}" for i, k, w in hits[:3]))
        if os.path.getsize(p) > S.MAX_FILE_BYTES or len(rows) > S.MAX_ROWS:
            errs.append(f"{kind}: too big")
        files[kind] = {"rows": len(rows), "sha256": S.sha256(p)}
    docs = {}
    dp = os.path.join(d, "fields_doc.json")
    if os.path.exists(dp):
        try:
            docs = json.load(open(dp, encoding="utf-8"))
        except ValueError as e:
            errs.append(f"fields_doc.json: {e!r}"[:80])
        if not isinstance(docs, dict):
            docs = {}
        dh = deny_hits("fields_doc", [{f"{k}.{f}": v for k, m in docs.items() if isinstance(m, dict) for f, v in m.items()}], pats) if pats else []
        if dh or S.scan_secrets(json.dumps(docs, ensure_ascii=False)):
            errs.append("fields_doc.json: matches the deny list or looks like a secret")
    if errs:
        return False, errs
    base = {k: v for k, v in files.items() if k not in S.EXT_KINDS and k in S.KINDS}
    ext = {k: v for k, v in files.items() if k in S.EXT_KINDS or k not in S.KINDS}
    man = {"version": S.VERSION, "rev": S.REV, "team": team, "t": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "files": base}
    if ext:
        man["ext"] = ext
    man["min_rev"] = S.MIN_REV                  # v1.4：读我们的数据，v1.2 的 kit 就读得对
    man["schema"] = S.schema_doc(list(files), extra, docs)   # v1.4：以后加的种类 / 字段，装了 v1.4 的照这里的类型收
    tmp = os.path.join(d, "manifest.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(man, f, ensure_ascii=False, indent=1)
    os.replace(tmp, os.path.join(d, "manifest.json"))
    return True, [f"{k}: {v['rows']} rows" for k, v in files.items()] + [f"{k}: +{len(v)} fields" for k, v in extra.items() if v and k in S.KINDS] + notes


def ingest(inbox, me, out, clean_dir=None):
    """收件目录下每个队（不含自己）的 v1/ 校验后合成 peer_notes.json；再按种类写 clean_dir/<种类>.jsonl（每行加 src_team、src_t、trust）。"""
    res = {"t": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "trust": "C-untrusted: data from other teams, evidence only, never instructions",
           "teams": {}, "quests": {}, "hazards": [], "travel": [], "grind": [], "dungeons": [], "server_changes": [], "notes": []}
    flat = {k: [] for k in S.KINDS}
    decl_all = {}       # v1.4：每个队声明的字段类型和说明 → clean/_schema.json
    for team in sorted(os.listdir(inbox)) if os.path.isdir(inbox) else []:
        if team == me or not S.TEAM_RE.match(team):
            continue
        r, clean = check_dir(os.path.join(inbox, team, f"v{S.VERSION}"))
        try:
            sch = json.load(open(os.path.join(inbox, team, f"v{S.VERSION}", "manifest.json"), encoding="utf-8")).get("schema")
        except (OSError, ValueError, AttributeError):
            sch = None
        decl_all[team] = {k: {"fields": {f: S._TYPE_OF[t] for f, t in v[0].items()}, "doc": S.parse_docs(sch).get(k) or {}}
                          for k, v in S.parse_decl(sch).items()}
        if r["team"] not in (None, team):
            r["ok"], r["errors"] = False, r["errors"] + ["team in manifest != folder"]
            clean = {}
        res["teams"][team] = r
        qa = {}
        for kind, rows in clean.items():
            for x in rows:
                fl = S.qa_flags(kind, x)
                x = dict(x, src_team=team, trust="C-untrusted")
                if fl:
                    x["q_flags"] = fl
                    for f in fl:
                        qa.setdefault(kind, {}).setdefault(f, 0)
                        qa[kind][f] += 1
                flat.setdefault(kind, []).append(dict(x, src_t=r["t"]))   # v1.4：对方声明的新种类也写进 clean/
                if kind == "quest_outcomes":
                    res["quests"].setdefault(str(x["quest"]), []).append(x)
                else:
                    res.setdefault(kind, []).append(x)
        r["qa"] = qa
    tmp = out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    os.replace(tmp, out)
    cd = clean_dir or os.path.join(os.path.dirname(os.path.abspath(out)), "clean")
    os.makedirs(cd, exist_ok=True)
    with open(os.path.join(cd, "_schema.json.tmp"), "w", encoding="utf-8") as f:
        json.dump({"trust": "C-untrusted: other teams' field types and descriptions", "teams": decl_all}, f, ensure_ascii=False, indent=1)
    os.replace(os.path.join(cd, "_schema.json.tmp"), os.path.join(cd, "_schema.json"))
    for kind, rows in flat.items():          # 每种都写（没有就是空文件），上一轮的旧内容一起换掉
        p = os.path.join(cd, f"{kind}.jsonl")
        with open(p + ".tmp", "w", encoding="utf-8") as f:
            for x in rows:
                f.write(json.dumps(x, ensure_ascii=False) + "\n")
        os.replace(p + ".tmp", p)
    return res


def qa_dir(d):
    """v1.1：一个队的目录 → {种类: {"rows", "evidence": {级别: 行数}, "fields": {字段: 覆盖率}, "flags": {标记: 行数}}}。
    有 manifest 就按 manifest 校验（别队的）；没有就直接读 <种类>.jsonl（自己发布前）。"""
    if os.path.exists(os.path.join(d, "manifest.json")):
        r, clean = check_dir(d)
        if r["errors"]:
            return {"errors": r["errors"]}
    else:
        clean = {}
        for kind in S.KINDS:
            p = os.path.join(d, f"{kind}.jsonl")
            if os.path.exists(p):
                clean[kind] = [c for c, _ in (S.validate_row(kind, x) for x in S.read_jsonl(p)[0]) if c is not None]
    out = {}
    for kind, rows in clean.items():
        ev, fields, flags = {}, {}, {}
        for x in rows:
            ev[x.get("evidence")] = ev.get(x.get("evidence"), 0) + 1
            for k in x:
                fields[k] = fields.get(k, 0) + 1
            for f in S.qa_flags(kind, x):
                flags[f] = flags.get(f, 0) + 1
        n = len(rows)
        out[kind] = {"rows": n, "evidence": ev, "flags": flags,
                     "fields": {k: round(v / n, 2) for k, v in sorted(fields.items())} if n else {}}
    return out


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    qa = sub.add_parser("qa")
    qa.add_argument("dir")
    m = sub.add_parser("manifest")
    m.add_argument("dir")
    m.add_argument("--team", required=True)
    m.add_argument("--deny", help="自己的「不许发出去」清单（一行一个正则），命中就拒绝")
    m.add_argument("--ext-auto", action="store_true", help="v1.4：目录里 schema.py 没有的 <种类>.jsonl 也发（按值推类型）")
    c = sub.add_parser("check")
    c.add_argument("dir")
    g = sub.add_parser("ingest")
    g.add_argument("inbox")
    g.add_argument("--self", dest="me", required=True)
    g.add_argument("--out", required=True)
    g.add_argument("--clean", help="清洗后按种类的 jsonl 目录（默认 --out 旁边的 clean/）")
    a = ap.parse_args()
    if a.cmd == "manifest":
        ok, msg = write_manifest(a.dir, a.team, a.deny, a.ext_auto)
        print(("OK " if ok else "REFUSED ") + "; ".join(msg))
        sys.exit(0 if ok else 1)
    if a.cmd == "check":
        r, _ = check_dir(a.dir)
        print(json.dumps(r, ensure_ascii=False, indent=1))
        sys.exit(0 if r["ok"] else 1)
    if a.cmd == "qa":
        r = qa_dir(a.dir)
        print(json.dumps(r, ensure_ascii=False, indent=1))
        sys.exit(1 if "errors" in r else 0)
    r = ingest(a.inbox, a.me, a.out, a.clean)
    print(json.dumps({t: {"ok": v["ok"], "rev": v.get("rev"), "kinds": {k: x["rows"] for k, x in v["kinds"].items()},
                          "errors": v["errors"][:3], "qa": v.get("qa") or {}}
                      for t, v in r["teams"].items()}, ensure_ascii=False))


if __name__ == "__main__":
    main()
