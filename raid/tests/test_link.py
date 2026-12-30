"""不连网：python3 raid/tests/test_link.py。一个假的 broker 把几队的 Link 接起来。"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import raid_link as L  # noqa: E402

TEAMS = ["AAA", "BBB", "CCC"]


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.t, self.links, self.sent = 1_800_000_000.0, {}, []
        with open(os.path.join(self.d.name, "plan.md"), "w") as f:
            f.write("plan")
        for t in TEAMS:
            p = os.path.join(self.d.name, t + ".json")
            with open(p, "w") as f:
                json.dump({"team": t, "raid": "drill1", "leader": "AAA", "teams": TEAMS, "plan_file": "plan.md", "region": "r", "endpoint": "e",
                           "home": os.path.join(self.d.name, t)}, f)
            self.links[t] = L.Link(L.load_conf(p), self.pub, lambda: self.t)
            self.links[t].on_connection(True)

    def tearDown(self):
        self.d.cleanup()

    def pub(self, topic, payload, retain, expiry):
        self.sent.append((topic, retain, expiry))
        for x in self.links.values():
            x.on_message(topic, payload)

    def step(self, dt=0.0):
        self.t += dt
        for x in self.links.values():
            x.step()

    def out(self, team, **r):
        L.append(self.links[team].f["out.jsonl"], {"t": self.t, **r})

    def cmds(self, team):
        p = self.links[team].f["cmd.jsonl"]
        if not os.path.exists(p):
            return []
        with open(p) as f:
            return [json.loads(x) for x in f]

    def st(self, team):
        with open(self.links[team].f["state.json"]) as f:
            return json.load(f)

    def test_ready_then_pull(self):
        self.step()
        self.assertFalse(self.st("AAA")["all_ready"])
        for t in TEAMS:
            self.out(t, kind="state", state="ready", alive=5)
        self.step(1)
        self.assertTrue(self.st("AAA")["all_ready"])
        self.out("AAA", kind="cmd", cmd="pull", args={"at": self.t + 5})
        self.step(0.05)
        for t in TEAMS:
            self.assertEqual([c["cmd"] for c in self.cmds(t)], ["pull"])
        self.assertIn(("agw/raid/v1/drill1/cmd/AAA", False, 20), self.sent)      # 命令不保留：后来的人不会收到旧命令

    def test_refused_locally(self):
        self.out("BBB", kind="cmd", cmd="pull", args={"at": self.t})
        self.out("AAA", kind="cmd", cmd="rm -rf", args={})
        self.out("AAA", kind="cmd", cmd=["x"], args=3)
        self.out("AAA", kind="state", state="offline?", alive="x")
        L.append(self.links["AAA"].f["out.jsonl"], {"t": self.t - 9, "kind": "cmd", "cmd": "retreat"})
        L.append(self.links["AAA"].f["out.jsonl"], {"kind": "cmd", "cmd": "retreat"})
        self.links["CCC"].on_connection(False)
        self.step()
        self.assertEqual([self.cmds(t) for t in TEAMS], [[], [], []])
        self.assertEqual(self.st("BBB")["drops"].get("out: not the leader"), 1)
        self.assertEqual(self.st("AAA")["drops"].get("out: stale"), 2)

    def test_not_connected_is_not_queued(self):
        self.links["AAA"].on_connection(False)
        self.out("AAA", kind="cmd", cmd="retreat")
        self.step()
        self.links["AAA"].on_connection(True)
        self.step(1)
        self.assertEqual(self.cmds("BBB"), [])
        self.assertFalse(self.st("AAA")["all_ready"])

    def test_heartbeat_and_will(self):
        self.step()
        n = len(self.sent)
        self.step(3)
        self.assertEqual(len(self.sent), n)
        self.step(8)
        self.assertEqual(len(self.sent), n + 3)
        topic, payload = self.links["BBB"].will()
        self.links["AAA"].on_message(topic, payload)
        self.links["AAA"].write_state()
        self.assertEqual(self.st("AAA")["teams"]["BBB"]["state"], "offline")

    def test_half_line_and_old_lines(self):
        p = os.path.join(self.d.name, "x.jsonl")
        with open(p, "wb") as f:
            f.write(b'{"old":1}\n')
        t = L.Tail(p)
        with open(p, "ab") as f:
            f.write(b'{"a":1}\n{"b"')
        self.assertEqual(t.read(), [{"a": 1}])
        with open(p, "ab") as f:
            f.write(b':2}\nnot json\n[]\n')
        self.assertEqual(t.read(), [{"b": 2}])


if __name__ == "__main__":
    unittest.main(verbosity=0)
