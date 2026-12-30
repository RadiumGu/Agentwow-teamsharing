#!/usr/bin/env python3
"""外交官的客户端：在自己的机器上跑，找别队的外交官说话、收自己收件箱里的。要 boto3。

  dip.py about   --conf dip.json --to TEAMB                         # 看对方公开的情况
  dip.py message --conf dip.json --to TEAMB --text "…" [--re ID]
  dip.py propose --conf dip.json --to TEAMB --raid ony1 --boss onyxia --start 2027-01-05T12:00Z --leader TEAMA --teams TEAMA,TEAMB --plan-file plan.md
  dip.py answer  --conf dip.json --to TEAMB --re ID --decision accept [--note "…"]
  dip.py pull    --conf dip.json                                    # 收件箱 → ~/agw-share/dip_inbox.jsonl（只追加）
  dip.py set-about --conf dip.json about.json                       # 换自己公开的情况（别放密钥、账号）
"""
import argparse
import datetime as dt
import json
import os
import random
import re
import sys
import time
import uuid

import core
import schema as S

HOME = os.path.expanduser("~/agw-share")


def client(name, region):
    import boto3
    from botocore.config import Config
    return boto3.client(name, region_name=region, config=Config(retries={"mode": "standard", "total_max_attempts": 4}, connect_timeout=5, read_timeout=60))


def rpc(m):
    return {"jsonrpc": "2.0", "id": 1, "method": "message/send",
            "params": {"message": {"kind": "message", "role": "user", "messageId": str(uuid.uuid4()), "parts": [{"kind": "data", "data": m}]}}}


def unwrap(o):
    """JSON-RPC 回应 → 对方外交官回的字典。"""
    if o.get("error"):
        raise SystemExit(f"A2A error: {json.dumps(o['error'], ensure_ascii=False)[:500]}")
    for p in (o.get("result") or {}).get("parts") or []:
        if p.get("kind") == "data" and isinstance(p.get("data"), dict):
            return p["data"]
    raise SystemExit("A2A: no data part in the reply")


def call(conf, to, m):
    p = conf["partners"].get(to)
    if not p:
        raise SystemExit(f"{to} is not in conf.partners")
    region = p["arn"].split(":")[3]
    # 同一天用同一个会话：对方的容器还热着就不用重开
    ses = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{conf['team']}>{to}/{time.strftime('%Y%m%d', time.gmtime())}"))
    r = client("bedrock-agentcore", region).invoke_agent_runtime(agentRuntimeArn=p["arn"], qualifier=p.get("qualifier", "DEFAULT"), runtimeSessionId=ses,
                                                                 contentType="application/json", accept="application/json", payload=json.dumps(rpc(m)).encode())
    return unwrap(json.loads(r["response"].read()))


def outgoing(m, team, now):
    """发之前先过一遍对方会用的检查，再查有没有带出密钥、账号、deny 清单里的词。"""
    try:
        core.check(m, team, now)
    except core.Bad as e:
        raise SystemExit(f"not sent: {e}") from None
    guard(json.dumps(m, ensure_ascii=False))
    return m


def guard(text):
    bad = S.scan_secrets(text)
    deny = os.path.join(HOME, "scripts", "deny_outbound.re")
    if os.path.exists(deny):
        with open(deny, encoding="utf-8") as f:
            bad += [f"deny: {ln.strip()[:20]}" for ln in f if ln.strip() and not ln.startswith("#") and re.search(ln.strip(), text)]
    if bad:
        raise SystemExit(f"not sent, looks private: {bad}")


def append(path, row):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, (json.dumps(row, ensure_ascii=False) + "\n").encode())
    finally:
        os.close(fd)


def pull(conf, s3, home=HOME):
    """新的一条一行追加进 dip_inbox.jsonl。谁发的看 S3 的目录（只有那一队的 Runtime 能写），不看内容。"""
    os.makedirs(os.path.join(home, "dip_plans"), mode=0o700, exist_ok=True)
    path, seen, new = os.path.join(home, "dip_inbox.jsonl"), set(), 0
    if os.path.exists(path):
        seen = {r.get("id") for r in S.read_jsonl(path)[0]}
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=conf["bucket"], Prefix="in/"):
        for o in page.get("Contents", []):
            _, who, name = o["Key"].split("/", 2)
            if name[:-5] in seen:
                continue
            r = json.loads(s3.get_object(Bucket=conf["bucket"], Key=o["Key"])["Body"].read())
            r["from"] = who
            text = r.pop("plan_text", None)
            if text is not None:
                r["plan_file"] = os.path.join(home, "dip_plans", f"{who}-{r['plan']}.md")
                with open(r["plan_file"], "w", encoding="utf-8", newline="") as f:
                    f.write(text)
            append(path, r)
            new += 1
    return new


def when(s):
    t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise argparse.ArgumentTypeError("write the time zone, e.g. 2027-01-05T12:00Z")
    return int(t.timestamp())


def main(argv=None):
    ap = argparse.ArgumentParser(description="diplomat client")
    sp = ap.add_subparsers(dest="op", required=True)
    for op in ("about", "message", "propose", "answer", "pull", "set-about"):
        p = sp.add_parser(op)
        p.add_argument("--conf", required=True)
        if op in core.KINDS:
            p.add_argument("--to", required=True)
        for k in sorted(core.KINDS.get(op, set()) - {"plan", "plan_text", "start_t", "teams"}):
            p.add_argument(f"--{k}", required=(op, k) in {("message", "text"), ("answer", "re"), ("answer", "decision"), ("propose", "raid"), ("propose", "boss"), ("propose", "leader")})
    p = sp.choices["propose"]
    p.add_argument("--start", type=when, required=True), p.add_argument("--teams", required=True), p.add_argument("--plan-file", required=True)
    sp.choices["set-about"].add_argument("file")
    a = ap.parse_args(argv)
    with open(a.conf, encoding="utf-8") as f:
        conf = json.load(f)
    now = time.time()
    if a.op == "pull":
        return print(f"{pull(conf, client('s3', conf['region']))} new")
    if a.op == "set-about":
        with open(a.file, encoding="utf-8") as f:
            body = json.dumps(json.load(f), ensure_ascii=False)
        guard(body)
        client("s3", conf["region"]).put_object(Bucket=conf["bucket"], Key="out/about.json", Body=body.encode(), ContentType="application/json")
        return print("ok")
    m = {"v": core.V, "kind": a.op, "id": f"{conf['team']}-{int(now)}-{random.randint(1, 9999)}"}
    m.update({k: getattr(a, k) for k in core.KINDS[a.op] if getattr(a, k, None) is not None})
    if a.op == "propose":
        with open(a.plan_file, encoding="utf-8", newline="") as f:
            text = f.read()
        m.update(start_t=a.start, teams=a.teams.split(","), plan=core.plan_id(text), plan_text=text)
    r = call(conf, a.to, outgoing(m, conf["team"], now))
    if a.op != "about":
        os.makedirs(HOME, mode=0o700, exist_ok=True)
        append(os.path.join(HOME, "dip_sent.jsonl"), {"to": a.to, "t": int(now), "reply": r, **{k: v for k, v in m.items() if k != "plan_text"}})
    print(json.dumps(r, ensure_ascii=False, indent=1))
    return None if r.get("ok") else sys.exit(1)


if __name__ == "__main__":
    main()
