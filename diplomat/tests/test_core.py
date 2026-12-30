"""不连网：python3 diplomat/tests/test_core.py。"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import core  # noqa: E402
import dip  # noqa: E402

NOW = 1_800_000_000
PLAN = "站位：散开\r\n第二阶段：躲火\n"


class Mem:
    def __init__(self):
        self.d, self.n = {}, None

    def about(self):
        return {"levels": [40]}

    def count(self):
        return len(self.d) if self.n is None else self.n

    def put(self, i, row):
        return self.d.setdefault(i, row) is row


def msg(**k):
    return {"v": 1, "kind": "message", "id": f"BBB-{NOW}-1", "text": "你们几点有空？", **k}


def prop(**k):
    return {"v": 1, "kind": "propose", "id": f"BBB-{NOW}-2", "raid": "ony1", "boss": "onyxia", "start_t": NOW + 3600, "leader": "AAA", "teams": ["AAA", "BBB"],
            "plan": core.plan_id(PLAN), "plan_text": PLAN, **k}


class T(unittest.TestCase):
    def setUp(self):
        self.s = Mem()

    def go(self, m):
        return core.handle(m, "AAA", "BBB", self.s, NOW)

    def bad(self, m):
        r = self.go(m)
        self.assertFalse(r["ok"], m)
        self.assertEqual(self.s.d, {})
        return r["error"]

    def test_good(self):
        self.assertEqual(self.go({"v": 1, "kind": "about"})["about"], {"levels": [40]})
        for m in (msg(), prop(), {"v": 1, "kind": "answer", "id": f"BBB-{NOW}-3", "re": f"AAA-{NOW}-9", "decision": "accept"}):
            self.assertEqual(self.go(m)["status"], "stored")
            self.assertEqual(self.go(m)["status"], "already_have")
        self.assertEqual(len(self.s.d), 3)
        self.assertEqual(self.s.d[f"BBB-{NOW}-2"]["plan_text"], PLAN)

    def test_sender_comes_from_deployment(self):
        self.assertIn("BBB-", self.bad(msg(id=f"CCC-{NOW}-1")))
        self.go(msg(**{"from": "CCC"}))
        self.assertEqual(self.s.d[f"BBB-{NOW}-1"]["from"], "BBB")

    def test_unknown_fields_are_dropped_and_named(self):
        self.assertEqual(self.go(msg(run="rm"))["ignored"], ["run"])
        self.assertNotIn("run", self.s.d[f"BBB-{NOW}-1"])

    def test_text_is_cleaned(self):
        self.go(msg(text="看 https://evil.example/x"))
        self.assertNotIn("evil", self.s.d[f"BBB-{NOW}-1"]["text"])

    def test_refused(self):
        for m in (None, [], "x", {}, {"v": 2, "kind": "about"}, {"v": 1, "kind": ["about"]}, {"v": 1, "kind": "exec"}, msg(text=""), msg(text=5), msg(text="x" * 1801),
                  msg(id="../../x"), msg(id=f"BBB-{NOW}-1/../../y"), msg(topic="A B"), msg(re="x"),
                  prop(start_t=NOW - 1), prop(start_t=NOW + 99 * 86400), prop(start_t=float("nan")), prop(start_t=True), prop(teams=["AAA"]), prop(teams=["AAA", "CCC"]),
                  prop(teams=["BBB", "BBB"]), prop(teams=[["AAA"], "BBB"]), prop(leader="CCC"), prop(plan="0" * 12), prop(plan_text="x" * 16001), prop(plan_text="\ud800"),
                  prop(raid="A/#"), {"v": 1, "kind": "answer", "id": f"BBB-{NOW}-3", "decision": "accept"},
                  {"v": 1, "kind": "answer", "id": f"BBB-{NOW}-3", "re": f"AAA-{NOW}-9", "decision": "maybe"}):
            self.bad(m)

    def test_full_inbox(self):
        self.s.n = core.INBOX_MAX
        self.assertIn("full", self.bad(msg()))

    def test_pull(self):
        rows = {f"in/BBB/BBB-{NOW}-2.json": {**prop(), "from": "ZZZ"}}

        class S3:
            def get_paginator(self, _):
                return self

            def paginate(self, **_):
                return [{"Contents": [{"Key": k} for k in rows]}]

            def get_object(self, Bucket, Key):
                import io
                return {"Body": io.BytesIO(json.dumps(rows[Key]).encode())}
        with tempfile.TemporaryDirectory() as h:
            self.assertEqual([dip.pull({"bucket": "b"}, S3(), h) for _ in range(2)], [1, 0])
            with open(os.path.join(h, "dip_inbox.jsonl")) as f:
                r = json.loads(f.read())
            self.assertEqual(r["from"], "BBB")
            with open(r["plan_file"], encoding="utf-8", newline="") as f:
                self.assertEqual(core.plan_id(f.read()), r["plan"])

    def test_private_things_do_not_leave(self):
        with self.assertRaises(SystemExit):
            dip.outgoing(msg(text="账号 " + "1234" * 3), "BBB", NOW)


if __name__ == "__main__":
    unittest.main()
