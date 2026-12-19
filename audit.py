"""Independent receipt checks and a compact evidence packet for local Spark."""

import argparse
import csv
import hashlib
import io
import json
import subprocess
from collections import Counter
from pathlib import Path

from record import COUNT, FIELDS, PROFILES

HERE = Path(__file__).resolve().parent
DECISIONS = {
    "SAMPLE_OK": "本次短测通过",
    "REPEAT": "记录不完整，重新采样",
    "CHECK_DATA": "读回校验失败，核对文件",
    "CHECK_START": "提交前已经超期，检查采集调度",
    "REDUCE_RATE": "写入与刷盘返回超期，降频后复测",
}


def dump(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def parse(raw):
    if not raw or len(raw) > 128_000:
        raise ValueError("Unexpected trace size")
    table = csv.reader(io.StringIO(raw.decode("ascii")))
    if tuple(next(table)) != FIELDS:
        raise ValueError("Unexpected CSV fields")
    rows = []
    for fields in table:
        if len(fields) != len(FIELDS) or not all(
            s.isdecimal() and len(s) <= 15 for s in fields
        ):
            raise ValueError("Expected a seven-column unsigned integer trace")
        rows.append(dict(zip(FIELDS, map(int, fields))))
    if len(rows) > COUNT * 2:
        raise ValueError("Unexpected number of receipts")
    return rows


def evaluate(rows, period):
    """Compute independently of the skill and model. Never drop an inconvenient row."""
    seen = Counter(row["frame"] for row in rows)
    gaps = [n for n in range(1, COUNT + 1) if not seen[n]]
    duplicates = sorted(n for n, count in seen.items() if count > 1)
    invalid, corrupt, late = [], [], []
    last_finish = last_id = 0
    for row in rows:
        fid = row["frame"]
        start, end, plan = row["start_us"], row["finish_us"], row["planned_us"]
        if (
            not 1 <= fid <= COUNT
            or fid <= last_id
            or plan != (fid - 1) * period
            or not plan <= start <= end
            or start < last_finish
            or end - start != row["write_us"]
            or end - plan != row["ready_us"]
            or row["read_ok"] not in (0, 1)
        ):
            invalid.append(fid)
        if not row["read_ok"]:
            corrupt.append(fid)
        if end > fid * period:
            late.append(fid)
        last_finish, last_id = end, fid

    if gaps or duplicates or invalid:
        action, frame = "REPEAT", (gaps or duplicates or invalid)[0]
    elif corrupt:
        action, frame = "CHECK_DATA", corrupt[0]
    elif late:
        frame = late[0]
        action = (
            "CHECK_START" if rows[frame - 1]["start_us"] > frame * period else "REDUCE_RATE"
        )
    else:
        action = "SAMPLE_OK"
        frame = max(rows, key=lambda row: row["ready_us"])["frame"]
    focus = next((row for row in rows if row["frame"] == frame), None)
    return dict(
        action=action,
        frame=frame,
        ready_us=focus["ready_us"] if focus else None,
        missing=gaps,
        duplicates=duplicates,
        malformed=invalid,
        read_errors=corrupt,
        late=late,
    )


def review(skill, rows, period):
    """Only the sensor receipts and skill statistics enter the model input."""
    field = skill["stats"]["numeric"]["ready_us"]
    if field["count"] != len(rows) or skill["summary"]["rows"] != len(rows):
        raise ValueError("Skill and receipt counts differ")
    if field["max"] != max(r["ready_us"] for r in rows):
        raise ValueError("Skill and receipt maxima differ")
    outlier = next((v for v in skill["outliers"] if v["field"] == "ready_us"), None)
    summary = {key: field[key] for key in ("count", "mean", "median", "q1", "q3", "max")}
    summary["iqr_count"] = outlier["count"] if outlier else 0
    summary["iqr_samples"] = outlier["samples"] if outlier else []
    packet = ["frame,start_lag_us,ready_us,read_ok"]
    for row in rows:
        packet.append(
            f'{row["frame"]},{row["start_us"] - row["planned_us"]},'
            f'{row["ready_us"]},{row["read_ok"]}'
        )
    return dict(
        required_frames=COUNT,
        budget_us=period,
        skill_stats=summary,
        receipts="\n".join(packet),
    )


def analyze(folder, result):
    meta = json.loads((folder / "capture.json").read_text())
    if meta["frames"] != COUNT or set(meta["runs"]) != set(PROFILES):
        raise ValueError("Expected the five configured cases")
    if (
        meta["protocol_sha256"]
        != hashlib.sha256((HERE / "PROTOCOL.md").read_bytes()).hexdigest()
    ):
        raise ValueError("The recorded protocol has changed")
    result.mkdir(parents=True, exist_ok=True)
    for name, fps in PROFILES.items():
        csv_file = folder / (name + ".csv")
        raw = csv_file.read_bytes()
        source = meta["runs"][name]
        digest = hashlib.sha256(raw).hexdigest()
        if digest != source["sha256"] or source["fps"] != fps:
            raise ValueError(f"Trace {name} disagrees with the capture manifest")
        rows = parse(raw)
        if len(rows) != source["rows"]:
            raise ValueError("Row count disagrees with manifest")
        period = 1_000_000 // fps
        verdict = evaluate(rows, period)
        if verdict["duplicates"] or verdict["malformed"] or not rows:
            raise ValueError("Receipt sequence or timings inconsistent. Rerun the capture.")
        data = subprocess.check_output(["node", HERE / "skill.mjs", csv_file], timeout=15)
        skill = json.loads(data)
        if skill["input_sha256"] != digest:
            raise ValueError("The skill read a different trace")
        packet = review(skill, rows, period)
        dump(result / (name + ".skill.json"), skill)
        dump(result / (name + ".input.json"), packet)
        dump(result / (name + ".check.json"), verdict)
        print(
            name,
            "rows",
            len(rows),
            "IQR flags",
            packet["skill_stats"]["iqr_count"],
            "late",
            len(verdict["late"]),
            verdict["action"],
            "frame",
            verdict["frame"],
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--traces", type=Path, default=HERE / "evidence/traces")
    parser.add_argument("--out", type=Path, default=HERE / "evidence/analysis")
    args = parser.parse_args()
    analyze(args.traces, args.out)
