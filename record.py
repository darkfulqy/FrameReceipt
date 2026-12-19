"""FrameReceipt: bounded APFS write probe using generated monochrome frame payloads."""

import argparse
import csv
import hashlib
import json
import os
import platform
import random
import shutil
import struct
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

if sys.platform == "darwin":
    import fcntl

COUNT = 48
FRAME_BYTES = 2048 * 2048
SEED = 20261219
FIELDS = ("frame", "planned_us", "start_us", "finish_us", "write_us", "ready_us", "read_ok")
PROFILES = {"A": 25, "B": 250, "C": 25, "D": 25, "E": 25}


def write_all(fd, data):
    remaining = memoryview(data)
    while remaining:
        n = os.write(fd, remaining)
        if n <= 0:
            raise OSError("No bytes written")
        remaining = remaining[n:]


def run_burst(volume, fps, pause=False):
    """Record absolute timestamps so one slow write cannot move later deadlines."""
    period = 1_000_000 // fps
    data = bytearray(random.Random(SEED).randbytes(FRAME_BYTES))
    rows = []
    with tempfile.TemporaryDirectory(dir=volume, prefix="framereceipt-") as directory:
        target = Path(directory) / "burst.raw"
        with target.open("xb", buffering=0) as stream:
            fd = stream.fileno()
            fcntl.fcntl(fd, fcntl.F_NOCACHE, 1)
            origin = time.monotonic_ns()
            for index in range(COUNT):
                frame = index + 1
                struct.pack_into("<Q", data, 0, frame)
                plan = index * period
                wait = origin + plan * 1000 - time.monotonic_ns()
                if wait > 0:
                    time.sleep(wait / 1_000_000_000)
                if pause and frame == 17:
                    time.sleep(0.075)
                start = (time.monotonic_ns() - origin) // 1000
                write_all(fd, data)
                fcntl.fcntl(fd, fcntl.F_FULLFSYNC)
                finish = (time.monotonic_ns() - origin) // 1000
                rows.append([frame, plan, start, finish, finish - start, finish - plan])

        with target.open("rb") as stream:
            for row in rows:
                struct.pack_into("<Q", data, 0, row[0])
                row.append(int(stream.read(FRAME_BYTES) == data))
            if stream.read(1):
                raise ValueError("Extra data at end of test file")
    return rows


def controls(reference):
    """Two replay-only controls. Leave the measured input unchanged."""
    gap = [list(row) for row in reference if row[0] != 17]
    changed = [list(row) for row in reference]
    changed[22][-1] = 0
    return {"D": gap, "E": changed}


def record(volume, folder, background=None):
    if sys.platform != "darwin" or not all(
        hasattr(fcntl, k) for k in ("F_FULLFSYNC", "F_NOCACHE")
    ):
        raise RuntimeError(
            "Physical capture requires macOS. Existing CSVs can be replayed on other systems."
        )
    if shutil.disk_usage(volume).free < 2 * (1 << 30):
        raise RuntimeError("Choose a volume with at least 2 GiB free")
    if folder.exists() and any(folder.iterdir()):
        raise FileExistsError("Choose an empty evidence directory to preserve earlier runs")
    folder.mkdir(parents=True, exist_ok=True)
    meta = dict(
        started_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        os="macOS " + platform.mac_ver()[0],
        arch=platform.machine(),
        python=platform.python_version(),
        frame_bytes=FRAME_BYTES,
        frames=COUNT,
        seed=SEED,
        clock="time.monotonic_ns",
        write_mode="F_NOCACHE + F_FULLFSYNC per frame",
        content="synthetic monochrome frame bytes, little-endian frame ID",
        protocol_sha256=hashlib.sha256(
            Path(__file__).with_name("PROTOCOL.md").read_bytes()
        ).hexdigest(),
        runs={},
    )
    if background:
        meta["background"] = background
    cases = {}
    for name in "ABC":
        cases[name] = run_burst(volume, PROFILES[name], pause=name == "C")
    cases.update(controls(cases["A"]))
    notes = {
        "A": "live",
        "B": "live",
        "C": "live + 75 ms sleep before frame 17",
        "D": "replay A without frame 17",
        "E": "replay A with frame 23 read_ok set to 0",
    }
    for name, rows in cases.items():
        path = folder / (name + ".csv")
        with path.open("x", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(FIELDS)
            writer.writerows(rows)
        meta["runs"][name] = dict(
            fps=PROFILES[name],
            rows=len(rows),
            source=notes[name],
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        )
        print(f"{name}   {PROFILES[name]:>3} fps   {len(rows):>2} rows   {notes[name]}")
    (folder / "capture.json").write_text(json.dumps(meta, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--volume",
        type=Path,
        default=Path.cwd(),
        help="existing directory on the target filesystem",
    )
    parser.add_argument("--out", type=Path, required=True, help="empty output directory")
    parser.add_argument(
        "--background", help="optional, public-safe note on concurrent activity"
    )
    args = parser.parse_args()
    record(args.volume, args.out, args.background)
