import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from audit import HERE, dump
from build_report import assemble
from decide import model_request, verify


class EvidenceChecks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        for name in ("traces", "analysis"):
            shutil.copytree(HERE / "evidence" / name, self.folder / name)

    def test_replay(self):
        data = assemble(self.folder)
        self.assertEqual(len(data["cases"]), 5)
        self.assertEqual(data["cases"]["D"]["check"]["missing"], [17])
        self.assertEqual(data["cases"]["E"]["check"]["read_errors"], [23])

    def test_detect_changed_trace(self):
        p = self.folder / "traces/A.csv"
        p.write_bytes(p.read_bytes() + b"\n")
        with self.assertRaisesRegex(ValueError, "trace A"):
            assemble(self.folder)

    def test_stale_packet(self):
        p = self.folder / "analysis/B.input.json"
        data = json.loads(p.read_text())
        data["budget_us"] += 100
        dump(p, data)
        with self.assertRaisesRegex(ValueError, "packet B"):
            assemble(self.folder)

    def test_skill_must_correspond_to_input(self):
        p = self.folder / "analysis/E.skill.json"
        shutil.copyfile(self.folder / "analysis/A.skill.json", p)
        with self.assertRaisesRegex(ValueError, "skill input E"):
            assemble(self.folder)

    def test_model_has_no_answer_sheet(self):
        for name in "ABCDE":
            packet = json.loads((self.folder / f"analysis/{name}.input.json").read_text())
            request = model_request(packet)
            shown = json.loads(request["messages"][-1]["content"])
            self.assertEqual(
                set(shown), {"required_frames", "budget_us", "skill_stats", "receipts"}
            )
            self.assertFalse(
                any(k in shown for k in ("case", "action", "frame", "truth", "expected"))
            )

    def test_missing_is_not_zero(self):
        facts = {"action": "REPEAT", "frame": 17, "ready_us": None}
        self.assertFalse(verify({"action": "REPEAT", "frame": 17}, facts)["ready_us"])
        self.assertFalse(verify(dict(facts, ready_us=0), facts)["ready_us"])
        self.assertTrue(all(verify(facts, facts).values()))

    def test_no_implicit_type_coercion(self):
        facts = {"action": "SAMPLE_OK", "frame": 1, "ready_us": 7800}
        self.assertFalse(verify(dict(facts, frame=True), facts)["frame"])
        self.assertFalse(verify(dict(facts, ready_us="7800"), facts)["ready_us"])
        self.assertFalse(any(verify("PASS", facts).values()))

    def test_incorrect_advice_cannot_pass(self):
        facts = {"action": "CHECK_DATA", "frame": 23, "ready_us": 5341}
        self.assertFalse(all(verify(dict(facts, action="SAMPLE_OK"), facts).values()))


if __name__ == "__main__":
    unittest.main()
