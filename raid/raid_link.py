#!/usr/bin/env python3
"""raid-link：每队跑一个，连 hub 的 MQTT（AWS IoT Core），再用本地文件分给自己的 5 个角色。

  python3 raid_link.py run  --conf raid.json                 # 常驻：连上、收命令、报状态
  python3 raid_link.py send --conf raid.json pull --in 5     # 只有团长队能发（别队发了，别人也不认）
  python3 raid_link.py state --conf raid.json ready --alive 5
  python3 raid_link.py show --conf raid.json                 # 现在谁准备好了、最近的命令
  python3 raid_link.py plan-id 攻略文件                       # 算攻略编号，四队要一样

游戏程序只要读 <home>/cmd.jsonl（一行一条已经核过的命令，只追加）和 state.json。它不直接碰网络。
`run` 要 awsiotsdk 和 boto3；别的子命令只用标准库。配置见 raid.example.json。
"""
import argparse
import hashlib
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wire as W  # noqa: E402

HEARTBEAT_S = 10.0
OUT_STALE_S = 5.0          # 发件箱里放了这么久还没发的命令不再发
TICK_S = 0.05


def plan_id(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()[:12]


def load_conf(path):
    with open(path, encoding="utf-8") as f:
        c = json.load(f)
    base = os.path.dirname(os.path.abspath(path))
    for k in ("team", "raid", "leader", "teams", "region", "endpoint", "plan_file"):
        if not c.get(k):
            raise SystemExit(f"conf: missing {k}")
    c["plan"] = plan_id(os.path.join(base, os.path.expanduser(c["plan_file"])))
    c["home"] = os.path.join(os.path.expanduser(c.get("home", "~/agw-share/raid")), c["raid"])
    if c["team"] not in c["teams"] or c["leader"] not in c["teams"]:
        raise SystemExit("conf: team and leader must be in teams")
    W.topic(c["raid"], "cmd", c["team"])
    return c


def append(path, row):
    """一行一次 write：几个进程同时追加也不会插到一行中间。"""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, (json.dumps(row, ensure_ascii=False) + "\n").encode())
    finally:
        os.close(fd)


def save(path, obj):
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


class Tail:
    """从现在的文件末尾往后读新行；半行留到下次。"""

    def __init__(self, path):
        self.path, self.buf = path, b""
        self.pos = os.path.getsize(path) if os.path.exists(path) else 0

    def read(self):
        if not os.path.exists(self.path):
            return []
        size = os.path.getsize(self.path)
        if size < self.pos:
            self.pos, self.buf = 0, b""
        if size == self.pos:
            return []
        with open(self.path, "rb") as f:
            f.seek(self.pos)
            data = f.read()
        self.pos += len(data)
        *lines, self.buf = (self.buf + data).split(b"\n")
        rows = []
        for ln in lines:
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if isinstance(r, dict):
                rows.append(r)
        return rows


class Link:
    """不管网络：publish(topic, bytes, retain, expiry_s) 由外面给，收到的交给 on_message。测试里换成假的。"""

    def __init__(self, conf, publish, now=time.time):
        self.c, self.publish, self.now = conf, publish, now
        self.boot = now()
        self.tx = W.Sender(conf["plan"], self.boot)
        self.rx = W.Receiver(conf["raid"], conf["leader"], conf["plan"], conf["teams"])
        os.makedirs(conf["home"], mode=0o700, exist_ok=True)
        self.f = {k: os.path.join(conf["home"], k) for k in ("cmd.jsonl", "out.jsonl", "state.json")}
        self.out = Tail(self.f["out.jsonl"])
        self.state, self.alive, self.beat = "online", None, 0.0
        self.connected, self.drops, self.lock = False, {}, threading.RLock()

    def will(self):
        return W.topic(self.c["raid"], "status", self.c["team"]), W.dumps(self.tx.status("offline", self.boot))

    def on_message(self, topic, payload):
        with self.lock:
            now = self.now()
            kind, who, m = self.rx.feed(topic, payload, now)
            if kind == "cmd":
                append(self.f["cmd.jsonl"], {"from": who, "got_t": round(now, 3), **m})
            elif kind == "drop":
                self.drops[who] = self.drops.get(who, 0) + 1
            self.write_state()

    def on_connection(self, up):
        with self.lock:
            self.connected, self.beat = up, 0.0
            self.write_state()

    def write_state(self):
        now = self.now()
        ok, miss = self.rx.ready(now)
        save(self.f["state.json"], {"t": round(now, 3), "connected": self.connected, "team": self.c["team"], "leader": self.c["leader"],
                                    "plan": self.c["plan"], "me": self.state, "all_ready": ok and self.connected, "missing": miss,
                                    "teams": self.rx.status, "drops": self.drops})

    def step(self):
        """主循环每 TICK_S 秒一次：发发件箱里的、到点报状态。"""
        with self.lock:
            now = self.now()
            for r in self.out.read():
                self.handle_out(r, now)
            if self.connected and now - self.beat >= HEARTBEAT_S:
                self.beat = now
                self.publish(W.topic(self.c["raid"], "status", self.c["team"]), W.dumps(self.tx.status(self.state, now, self.alive)), True, 120)
                self.write_state()

    def handle_out(self, r, now):
        t = r.get("t")
        if not W._num(t) or not -1 <= now - t <= OUT_STALE_S:
            return self.note("out: stale")
        if r.get("kind") == "state":
            try:
                W.check_status(self.tx.status(r.get("state"), now, r.get("alive")))
            except (W.Bad, TypeError):
                return self.note("out: bad state")
            self.state, self.alive, self.beat = r["state"], r.get("alive"), 0.0
            return None
        if self.c["team"] != self.c["leader"]:
            return self.note("out: not the leader")
        if not self.connected:
            return self.note("out: not connected")
        try:
            m = self.tx.cmd(r.get("cmd"), r.get("args"), now)
        except (W.Bad, TypeError, ValueError):
            return self.note("out: bad command")
        self.publish(W.topic(self.c["raid"], "cmd", self.c["team"]), W.dumps(m), False, max(1, int(m["ttl"])))
        return None

    def note(self, why):
        self.drops[why] = self.drops.get(why, 0) + 1
        self.write_state()


def aws_credentials(conf):
    """→ 每次连接时要凭证用的函数。conf.role_arn 有就去换 hub 账号里只管这一个团的小角色（过期前 10 分钟换新的）。"""
    import boto3
    from awscrt.auth import AwsCredentials
    ses, box = boto3.Session(region_name=conf["region"]), {}

    def get():
        if conf.get("role_arn"):
            if not box or box["exp"] - time.time() < 600:
                c = ses.client("sts").assume_role(RoleArn=conf["role_arn"], RoleSessionName=f"raid-{conf['team']}", DurationSeconds=3600)["Credentials"]
                box.update(c=c, exp=c["Expiration"].timestamp())
            c = box["c"]
            return AwsCredentials(c["AccessKeyId"], c["SecretAccessKey"], c["SessionToken"], c["Expiration"])
        c = ses.get_credentials().get_frozen_credentials()
        return AwsCredentials(c.access_key, c.secret_key, c.token)
    return get


def run(conf):
    import fcntl
    from awscrt import auth, mqtt5
    from awsiot import mqtt5_client_builder
    os.makedirs(conf["home"], mode=0o700, exist_ok=True)
    lock = open(os.path.join(conf["home"], ".lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)      # 同一个 client id 开两个会互相踢下线
    except OSError:
        raise SystemExit("raid_link is already running for this raid") from None
    box = {}

    def publish(topic, payload, retain, expiry):
        fut = box["client"].publish(mqtt5.PublishPacket(topic=topic, payload=payload, qos=mqtt5.QoS.AT_LEAST_ONCE, retain=retain,
                                                        message_expiry_interval_sec=expiry))
        fut.add_done_callback(lambda f: f.exception() and print(f"publish failed: {f.exception()}", file=sys.stderr, flush=True))

    link = Link(conf, publish)
    wt, wp = link.will()
    subs = [mqtt5.Subscription(topic_filter=f"{W.ROOT}/{conf['raid']}/{k}/+", qos=mqtt5.QoS.AT_LEAST_ONCE) for k in ("cmd", "status")]

    def connected(_):
        # 回调在库自己的线程里，不能在这里等结果
        def done(f):
            bad = f.exception() or [c for c in f.result().reason_codes if int(c) >= 128]
            if bad:
                print(f"subscribe refused: {bad}", file=sys.stderr, flush=True)
            else:
                print("connected", flush=True)
                link.on_connection(True)
        box["client"].subscribe(mqtt5.SubscribePacket(subscriptions=subs)).add_done_callback(done)

    def down(_):
        link.on_connection(False)

    box["client"] = mqtt5_client_builder.websockets_with_default_aws_signing(
        region=conf["region"], credentials_provider=auth.AwsCredentialsProvider.new_delegate(aws_credentials(conf)), endpoint=conf["endpoint"],
        client_id=f"raid-{conf['team']}-{conf['raid']}", keep_alive_interval_sec=30, ping_timeout_ms=10000,
        min_reconnect_delay_ms=500, max_reconnect_delay_ms=5000,
        offline_queue_behavior=mqtt5.ClientOperationQueueBehaviorType.FAIL_ALL_ON_DISCONNECT,     # 断线时的命令不攒着，重连后不补发
        will=mqtt5.PublishPacket(topic=wt, payload=wp, qos=mqtt5.QoS.AT_LEAST_ONCE, retain=True),
        on_publish_received=lambda d: link.on_message(d.publish_packet.topic, bytes(d.publish_packet.payload or b"")),
        on_lifecycle_connection_success=connected, on_lifecycle_disconnection=down,
        on_lifecycle_connection_failure=lambda d: print(f"connect failed: {d.exception}", file=sys.stderr, flush=True))
    box["client"].start()
    try:
        while True:
            link.step()
            time.sleep(TICK_S)
    except KeyboardInterrupt:
        pass
    finally:
        box["client"].stop()
        time.sleep(0.5)


def main(argv=None):
    ap = argparse.ArgumentParser(description="raid-link")
    sp = ap.add_subparsers(dest="op", required=True)
    for op in ("run", "show", "send", "state"):
        sp.add_parser(op).add_argument("--conf", required=True)
    s = sp.choices["send"]
    s.add_argument("cmd", choices=sorted(W.CMDS))
    s.add_argument("--in", dest="in_s", type=float, help="pull：几秒后一起开打")
    s.add_argument("--target"), s.add_argument("--to"), s.add_argument("--mark"), s.add_argument("--team")
    s = sp.choices["state"]
    s.add_argument("state", choices=sorted(W.STATES - {"offline"}))
    s.add_argument("--alive", type=int)
    sp.add_parser("plan-id").add_argument("file")
    a = ap.parse_args(argv)
    if a.op == "plan-id":
        return print(plan_id(a.file))
    c = load_conf(a.conf)
    if a.op == "run":
        return run(c)
    if a.op == "show":
        p = os.path.join(c["home"], "state.json")
        return print(open(p, encoding="utf-8").read() if os.path.exists(p) else "not running yet")
    now, out = time.time(), os.path.join(c["home"], "out.jsonl")
    if a.op == "send":
        args = {k: v for k, v in (("target", a.target), ("to", a.to), ("mark", a.mark), ("team", a.team)) if v is not None}
        if a.in_s is not None:
            args["at"] = now + a.in_s
        try:
            W.Sender(c["plan"], now).cmd(a.cmd, args, now)
        except W.Bad as e:
            raise SystemExit(f"bad command: {e}") from None
        if c["team"] != c["leader"]:
            raise SystemExit(f"only {c['leader']} leads this raid")
        row = {"kind": "cmd", "cmd": a.cmd, "args": args, "t": now}
    else:
        row = {"kind": "state", "state": a.state, "alive": a.alive, "t": now}
    os.makedirs(c["home"], mode=0o700, exist_ok=True)
    append(out, row)


if __name__ == "__main__":
    main()
