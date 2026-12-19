import json
import shutil
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from audit import HERE, dump
from build_report import assemble
from decide import CHECKSUM, MODEL, REVISION, model_request, verify


class ModelGateTests(unittest.TestCase):
    """These are synthetic test doubles only. They never write to the evidence folder."""

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.sim = self.path / "test-double"
        self.sim.mkdir()
        for name in ("traces", "analysis"):
            shutil.copytree(HERE / "evidence" / name, self.path / name)
        dump(self.sim / "runtime.json", dict(sha256=CHECKSUM, revision=REVISION, model=MODEL))
        cases = []
        for key in "ABCDE":
            facts = json.loads((self.path / f"analysis/{key}.check.json").read_text())
            reply = {k: facts[k] for k in ("frame", "ready_us", "action")}
            reply["explanation"] = "Unit test fixture"
            packet = json.loads((self.path / f"analysis/{key}.input.json").read_text())
            digest = json.loads((self.path / "traces/capture.json").read_text())["runs"][key][
                "sha256"
            ]
            dump(self.sim / f"{key}.request.json", model_request(packet))
            dump(self.sim / f"{key}.raw.txt", reply)
            cases.append(
                dict(
                    input_sha256=digest,
                    case=key,
                    finish_reason="stop",
                    match=verify(reply, facts),
                    verified=True,
                )
            )
        self.cases = cases
        dump(self.sim / "results.json", cases)

    def test_mismatched_model_action(self):
        p = self.sim / "E.raw.txt"
        reply = json.loads(p.read_text())
        reply["action"] = "SAMPLE_OK"
        dump(p, reply)
        with self.assertRaisesRegex(ValueError, "verdict E"):
            assemble(self.path, self.sim.name)

    def test_match_must_not_override_truncation(self):
        self.cases[2]["finish_reason"] = "length"
        dump(self.sim / "results.json", self.cases)
        with self.assertRaisesRegex(ValueError, "verdict C"):
            assemble(self.path, self.sim.name)

    def test_reused_request_detected(self):
        shutil.copyfile(self.sim / "D.request.json", self.sim / "E.request.json")
        with self.assertRaisesRegex(ValueError, "model input E"):
            assemble(self.path, self.sim.name)

    def test_unexpected_model_hash(self):
        dump(self.sim / "runtime.json", dict(sha256="0" * 64, revision=REVISION, model=MODEL))
        with self.assertRaisesRegex(ValueError, "model revision"):
            assemble(self.path, self.sim.name)

    def test_partial_set_refused(self):
        dump(self.sim / "results.json", self.cases[:-1])
        with self.assertRaisesRegex(ValueError, "model cases"):
            assemble(self.path, self.sim.name)

    def test_honest_non_match_stays_visible(self):
        bad = self.sim / "B.raw.txt"
        bad.write_text("not a JSON answer")
        self.cases[1].update(
            verified=False, match=verify({}, dict(action="", frame=0, ready_us=0))
        )
        dump(self.sim / "results.json", self.cases)
        report = assemble(self.path, self.sim.name)
        self.assertFalse(report["cases"]["B"]["result"]["verified"])
        self.assertEqual(report["cases"]["B"]["raw"], "not a JSON answer")


if __name__ == "__main__":
    unittest.main()
