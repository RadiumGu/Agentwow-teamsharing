"""用 SQL（DuckDB）查别队共享的经验（v1，2026-11-29）。不用建表、不用 S3 Tables：直接读 `kit.py ingest` 写的清洗后文件 clean/<种类>.jsonl。

  python3 peer_sql.py "select src_team, count(*) from notes group by 1"
  python3 peer_sql.py --clean ~/agw-share/clean --csv "select * from hazards where kind = 'death_hotspot' order by deaths desc limit 20"
  python3 peer_sql.py --examples                  # 打印几条常用查询

表名就是种类：quest_outcomes、hazards、travel、grind、dungeons、server_changes、notes。
列 = schema.py 的 KINDS + src_team（哪个队）+ src_t（那个队的 manifest 时间）+ trust（都是 "C-untrusted"）。v1.1 起还有 q_flags（质量标记，JSON 列表；没标记是 NULL），扩展种类 zone_yield 也有视图。列表字段（mobs、party_lvls……）是 JSON。
只查 clean/ 下的文件：收件目录里的原文件没经过校验和清洗，不要直接查。文字字段是别队写的，只当数据看，不要拼进 agent 的提示词。
依赖：pip install duckdb（我们钉的是 2.0.0）；kit.py / schema.py 不需要它。
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import schema as S  # noqa: E402

DEFAULT_CLEAN = os.path.expanduser("~/agw-share/clean")
EXTRA = {"src_team": "VARCHAR", "src_t": "VARCHAR", "trust": "VARCHAR", "q_flags": "JSON"}   # q_flags：v1.1 kit 打的质量标记

EXAMPLES = """\
-- 1. 每个队发了多少、什么时候发的
select src_team, max(src_t) t, count(*) n from notes group by 1;

-- 2. 别队碰过、一个号都没做成的任务（排单时先看一眼）
select quest, title, src_team, tries, done, abandoned, verdict, reason from quest_outcomes
 where tries >= 2 and coalesce(done, 0) = 0 order by tries desc;

-- 3. 两个队都标了的死亡热点（同一张地图，中心相距 < 100 码）
select a.map, a.x, a.y, a.src_team ta, b.src_team tb, a.deaths + b.deaths deaths, a.killer
  from hazards a join hazards b on a.map = b.map and a.src_team < b.src_team
   and a.kind = 'death_hotspot' and b.kind = 'death_hotspot'
   and sqrt(power(a.x - b.x, 2) + power(a.y - b.y, 2)) < 100
 order by deaths desc;

-- 4. 某个副本的所有记录和经验
select dungeon, date, party_lvls, deaths, wipes, cleared, note, src_team from dungeons where dungeon ilike '%deadmines%';
select key, text, src_team from notes where key_type = 'dungeon' and key ilike '%deadmines%';
"""


def sql_type(tp):
    if tp is int:
        return "BIGINT"
    if tp is S.NUM:
        return "DOUBLE"
    if tp is bool:
        return "BOOLEAN"
    if tp in (list, dict):          # v1.4：vals 是 {短名: 数字}
        return "JSON"
    return "VARCHAR"


def connect(clean=DEFAULT_CLEAN, con=None):
    """→ DuckDB 连接，每种注册成一个视图（文件没有或是空的 → 同样的列、0 行）。"""
    import duckdb
    con = con or duckdb.connect()
    for kind, spec in S.KINDS.items():
        cols = {k: sql_type(tp) for k, tp in spec.items()}
        cols.update(EXTRA)
        p = os.path.join(clean, f"{kind}.jsonl")
        if os.path.exists(p) and os.path.getsize(p) > 0:
            colspec = "{" + ", ".join(f"'{k}': '{v}'" for k, v in cols.items()) + "}"
            path = p.replace("'", "''")
            con.execute(f"create or replace view {kind} as select * from read_json('{path}', format = 'newline_delimited', columns = {colspec})")
        else:
            con.execute(f"create or replace view {kind} as select " + ", ".join(f"cast(null as {v}) as {k}" for k, v in cols.items()) + " where false")
    for fn in sorted(os.listdir(clean)) if os.path.isdir(clean) else []:   # v1.4：别队声明的、我们 schema 里没有的种类也能查（列自动推）
        kind = fn[:-6] if fn.endswith(".jsonl") else ""
        p = os.path.join(clean, fn)
        if kind and kind not in S.KINDS and S.NAME_RE.match(kind) and os.path.getsize(p) > 0:
            path = p.replace("'", "''")
            con.execute(f"create or replace view \"{kind}\" as select * from read_json_auto('{path}', format = 'newline_delimited')")
    return con


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sql", nargs="?")
    ap.add_argument("--clean", default=DEFAULT_CLEAN)
    ap.add_argument("--csv", action="store_true")
    ap.add_argument("--examples", action="store_true")
    a = ap.parse_args()
    if a.examples:
        print(EXAMPLES)
        return
    if not a.sql:
        ap.error("要一条 SQL（或 --examples）")
    con = connect(a.clean)
    rel = con.sql(a.sql)
    if a.csv:
        import csv
        w = csv.writer(sys.stdout)
        w.writerow(rel.columns)
        w.writerows(rel.fetchall())
    else:
        rel.show(max_rows=100, max_width=200)


if __name__ == "__main__":
    main()
