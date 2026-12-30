"""不连网：python3 raid/tests/test_wire.py"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import wire as W  # noqa: E402

P, NOW = "0123456789ab", 1_800_000_000.0
TEAMS = ("AAA", "BBB", "CCC")


class T(unittest.TestCase):
    def setUp(self):
        self.s = W.Sender(P, NOW - 100)
        self.r = W.Receiver("zg1", "AAA", P, TEAMS)

    def feed(self, m, team="AAA", now=NOW, kind="cmd", raid="zg1"):
        return self.r.feed(W.topic(raid, kind, team), m if isinstance(m, bytes) else json.dumps(m).encode(), now)

    def test_ok_every_command(self):
        a = {"pull": {"at": NOW + 5}, "swap_tank": {"to": "BBB/2"}, "adds": {"team": "CCC"}}
        for c in W.CMDS:
            k, team, m = self.feed(self.s.cmd(c, a.get(c), NOW))
            self.assertEqual((k, team, m["cmd"]), ("cmd", "AAA", c))

    def test_only_leader(self):
        self.assertEqual(self.feed(self.s.cmd("retreat", now=NOW), team="BBB")[1], "not the leader")
        self.assertEqual(self.feed(self.s.cmd("retreat", now=NOW), team="ZZZ")[1], "not in this raid")
        self.assertEqual(self.feed(self.s.cmd("retreat", now=NOW), raid="other")[1], "not in this raid")

    def test_duplicate_old_and_restart(self):
        a, b = self.s.cmd("hold", now=NOW), self.s.cmd("spread", now=NOW)
        self.assertEqual(self.feed(b)[0], "cmd")
        self.assertEqual(self.feed(b)[1], "duplicate or old")
        self.assertEqual(self.feed(a)[1], "duplicate or old")      # 乱序到的旧命令不做
        s2 = W.Sender(P, NOW - 1)                                  # 团长重启：编号从 1 来，也要认
        self.assertEqual(self.feed(s2.cmd("retreat", now=NOW))[0], "cmd")
        self.assertEqual(self.feed(self.s.cmd("pull", {"at": NOW}, NOW))[1], "duplicate or old")

    def test_expired_and_clock(self):
        self.assertEqual(self.feed(self.s.cmd("hold", now=NOW - 11))[1], "expired")
        self.assertEqual(self.feed(self.s.cmd("hold", now=NOW + 6))[1], "clock")
        s = W.Sender(P, NOW + 1000)                                # 假的未来 boot 会挡住以后所有命令
        self.assertEqual(self.feed(s.cmd("hold", now=NOW))[1], "clock")
        self.assertEqual(self.feed(self.s.cmd("retreat", now=NOW))[0], "cmd")

    def test_plan(self):
        self.assertEqual(self.feed(W.Sender("f" * 12, NOW - 1).cmd("hold", now=NOW))[1], "plan mismatch")

    def test_bad_shapes(self):
        ok = self.s.cmd("pull", {"at": NOW + 1}, NOW)
        for ch in ({"cmd": "run_shell"}, {"cmd": ["pull"]}, {"cmd": None}, {"text": "hi"}, {"args": {"at": NOW, "x": 1}}, {"args": {}},
                   {"args": {"at": True}}, {"args": {"at": NOW + 999}}, {"args": []}, {"seq": 0}, {"seq": True}, {"ttl": 9999}, {"ttl": -1},
                   {"plan": "x"}, {"plan": None}, {"v": 2}, {"t": "now"}, {"boot": None}):
            self.assertEqual(self.feed({**ok, **ch})[0], "drop", ch)
        for raw in (b"", b"x", b"[]", b"null", b"\xff\xfe", b"[" * 1500, b'{"a":"' + b"x" * 3000 + b'"}', b'{"v":1,"seq":NaN}'):
            self.assertEqual(self.feed(raw)[0], "drop", raw[:20])
        self.assertEqual(self.feed(json.dumps({**ok, "t": float("nan")}).encode())[0], "drop")
        for t in ("x", "agw/raid/v1/zg1/cmd/AAA/x", "agw/raid/v2/zg1/cmd/AAA", "agw/raid/v1/zg1/chat/AAA", "agw/raid/v1/zg1/cmd/a b"):
            self.assertEqual(self.r.feed(t, W.dumps(ok), NOW)[0], "drop", t)

    def test_slot(self):
        for bad in ("BBB/6", "BBB", "bbb/1", "BBB/1; rm"):
            with self.assertRaises(W.Bad):
                self.s.cmd("swap_tank", {"to": bad}, NOW)
        self.assertEqual(self.s.seq, 0)                            # 发不出去的不占编号

    def test_status_and_ready(self):
        self.assertFalse(self.r.ready(NOW)[0])
        for t in TEAMS:
            self.assertEqual(self.feed(W.Sender(P, NOW - 9).status("ready", NOW, 5), team=t, kind="status")[0], "status")
        self.assertEqual(self.r.ready(NOW), (True, {}))
        self.assertEqual(self.r.ready(NOW + 31)[1]["AAA"], "stale")
        self.feed(W.Sender("f" * 12, NOW - 9).status("ready", NOW + 1), team="BBB", kind="status", now=NOW + 1)
        self.assertEqual(self.r.ready(NOW + 1)[1], {"BBB": "plan mismatch"})
        self.feed(W.Sender(P, NOW - 9).status("offline", NOW + 2), team="CCC", kind="status", now=NOW + 2)
        self.assertEqual(self.r.ready(NOW + 2)[1]["CCC"], "offline")
        self.assertEqual(self.feed(W.Sender(P, NOW - 9).status("ready", NOW), team="CCC", kind="status")[1], "old status")
        self.assertEqual(self.feed({"v": 1, "state": "ready", "t": NOW, "boot": NOW, "alive": 9}, kind="status")[0], "drop")

    def test_last_will(self):
        s = W.Sender(P, NOW - 500)
        will = s.status("offline", NOW - 500)                      # 连上时就写好的
        self.feed(s.status("ready", NOW), kind="status")
        self.assertEqual(self.feed(will, kind="status")[0], "status")
        self.assertEqual(self.r.ready(NOW)[1]["AAA"], "stale")
        self.assertEqual(self.r.status["AAA"]["state"], "offline")
        self.feed(s.status("ready", NOW + 1), kind="status", now=NOW + 1)
        self.assertEqual(self.r.status["AAA"]["state"], "ready")
        self.feed(W.Sender(P, NOW).status("ready", NOW + 2), kind="status", now=NOW + 2)
        self.assertEqual(self.feed(will, kind="status", now=NOW + 2)[1], "old status")   # 上一次启动的掉线通知不算


if __name__ == "__main__":
    unittest.main(verbosity=0)
