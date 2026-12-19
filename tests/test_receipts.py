import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from audit import evaluate, parse
from record import FIELDS, controls


def receipts(period=40000):
    return [
        [n, plan, plan, plan + 2000, 2000, 2000, 1]
        for n, plan in enumerate(range(0, 48 * period, period), 1)
    ]


def assess(rows):
    return evaluate([dict(zip(FIELDS, row)) for row in rows], 40000)


class AuditTests(unittest.TestCase):
    def test_exact_deadline(self):
        x = receipts()
        x[0][3:6] = [40000, 40000, 40000]
        self.assertEqual(assess(x)["action"], "SAMPLE_OK")

    def test_writer_crosses_deadline(self):
        x = receipts()
        x[-1][3:6] = [48 * 40000 + 5, 40005, 40005]
        result = assess(x)
        self.assertEqual(result["action"], "REDUCE_RATE")
        self.assertEqual(result["frame"], 48)

    def test_late_start(self):
        x = receipts()
        x[-1][2:6] = [48 * 40000 + 1, 48 * 40000 + 501, 500, 40501]
        self.assertEqual(assess(x)["action"], "CHECK_START")

    def test_controls_do_not_mutate_evidence(self):
        x = receipts()
        altered = controls(x)
        self.assertEqual(x, receipts())
        self.assertEqual(assess(altered["D"])["missing"], [17])
        self.assertIsNone(assess(altered["D"])["ready_us"])
        self.assertEqual(assess(altered["E"])["action"], "CHECK_DATA")
        self.assertEqual(assess(altered["E"])["frame"], 23)

    def test_missing_overrides_bad_read(self):
        x = receipts()
        x[1][-1] = 0
        self.assertEqual(assess(x[:-1])["action"], "REPEAT")

    def test_duplicate_even_with_right_row_count(self):
        x = receipts()
        x[7] = x[8]
        self.assertEqual(assess(x)["action"], "REPEAT")

    def test_overlapping_writes_cannot_pass(self):
        x = receipts()
        x[0][3:6] = [40001, 40001, 40001]
        self.assertEqual(assess(x)["malformed"], [2])

    def test_inconsistent_time_and_invalid_id(self):
        for field in (0, 1, 2, 3, 4, 5, 6):
            x = receipts()
            x[5][field] += 99
            self.assertEqual(assess(x)["action"], "REPEAT")

    def test_preserve_first_late_frame(self):
        x = receipts()
        x[0][2:6] = [70000, 75000, 5000, 75000]
        x[1][2:6] = [75000, 81000, 6000, 41000]
        x[2][2:6] = [81000, 82000, 1000, 2000]
        result = assess(x)
        self.assertEqual(result["late"], [1, 2])
        self.assertEqual((result["frame"], result["action"]), (1, "CHECK_START"))

    def test_malformed_rows(self):
        for raw in (b"", b"bad,data\n1,2", (",".join(FIELDS) + "\n1,0,0,x,0,0,1").encode()):
            with self.assertRaises(ValueError):
                parse(raw)


if __name__ == "__main__":
    unittest.main()
