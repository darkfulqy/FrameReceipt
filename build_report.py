"""Build a standalone evidence viewer. Nothing leaves the computer."""

import argparse
import hashlib
import json
import os
import re
from pathlib import Path
from urllib.parse import quote

from audit import DECISIONS, HERE, evaluate, parse, review
from decide import CHECKSUM, MODEL, REVISION, model_request, verify
from record import COUNT, FIELDS, FRAME_BYTES, PROFILES, controls


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def ensure(ok, detail):
    if not ok:
        raise ValueError("Evidence check failed: " + detail)


def assemble(folder, model_dir=None):
    meta = read(folder / "traces/capture.json")
    ensure(
        meta["protocol_sha256"]
        == hashlib.sha256((HERE / "PROTOCOL.md").read_bytes()).hexdigest(),
        "protocol digest",
    )
    ensure(meta["frames"] == COUNT and meta["frame_bytes"] == FRAME_BYTES, "protocol")
    runtime, scores = None, {}
    if model_dir:
        ensure(re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,40}", model_dir), "model run name")
        loc = folder / model_dir
        runtime = read(loc / "runtime.json")
        ensure(
            (runtime["model"], runtime["revision"], runtime["sha256"])
            == (MODEL, REVISION, CHECKSUM),
            "model revision",
        )
        result = read(loc / "results.json")
        scores = {r["case"]: r for r in result}
        ensure(set(scores) == set(PROFILES) and len(result) == len(PROFILES), "model cases")
    cases = {}
    for case, fps in PROFILES.items():
        period = 1_000_000 // fps
        info = meta["runs"][case]
        trace = (folder / "traces" / (case + ".csv")).read_bytes()
        digest = hashlib.sha256(trace).hexdigest()
        ensure(digest == info["sha256"] and info["fps"] == fps, f"trace {case}")
        rows = parse(trace)
        ensure(info["rows"] == len(rows), f"row count {case}")
        skill = read(folder / "analysis" / (case + ".skill.json"))
        ensure(skill["input_sha256"] == digest, f"skill input {case}")
        packet = review(skill, rows, period)
        ensure(packet == read(folder / "analysis" / (case + ".input.json")), f"packet {case}")
        facts = evaluate(rows, period)
        ensure(facts == read(folder / "analysis" / (case + ".check.json")), f"receipt {case}")
        result = scores.get(case)
        raw, answer = None, None
        if model_dir:
            ensure(
                model_request(packet, runtime.get("packet_mode","rows"), runtime.get("evidence_first",False)) == read(loc / (case + ".request.json")),
                f"model input {case}",
            )
            ensure(result["input_sha256"] == digest, f"stale model result {case}")
            raw = (loc / (case + ".raw.txt")).read_text()
            try:
                answer = json.loads(raw)
            except json.JSONDecodeError:
                answer = {}
            match = verify(answer, facts)
            verified = all(match.values()) and result["finish_reason"] == "stop"
            ensure(
                match == result["match"] and result["verified"] == verified, f"verdict {case}"
            )
        cases[case] = dict(
            rows=rows,
            check=facts,
            stats=packet["skill_stats"],
            period=period,
            fps=fps,
            raw=raw,
            result=result,
            parsed=answer,
            shown=(json.loads(read(loc / (case + ".request.json"))["messages"][-1]["content"])
                   if model_dir else packet),
        )
    expected = controls([[x[f] for f in FIELDS] for x in cases["A"]["rows"]])
    for name, sample in expected.items():
        ensure(
            cases[name]["rows"] == [dict(zip(FIELDS, row)) for row in sample], f"replay {name}"
        )
    return dict(
        cases=cases,
        actions=DECISIONS,
        runtime=runtime,
        run=model_dir,
        captured=meta["started_utc"].replace("+00:00", " UTC").replace("T", " ", 1),
        machine=meta.get("machine", meta["arch"]) + " · " + meta["os"],
        note=meta.get("background", "采样期间的后台任务会影响延迟。"),
    )


def build(out, folder, model_dir, bundle=False):

    def relative(path):
        return quote(
            Path(os.path.relpath(path.resolve(), out.resolve().parent)).as_posix(), safe="/.-_"
        )

    if bundle:
        plans = [
            ("receipt", "首轮 · 证据在前", folder, "receipt"),
            ("landmarks", "首轮 · 动作在前", folder, "landmarks"),
            ("rows", "首轮 · 原始逐帧表", folder, "model"),
            ("groups", "首轮 · 连续区间", folder, "groups"),
            ("timeline", "首轮 · 时间线", folder, "timeline"),
            ("repeat", "复测 · 证据在前", folder / "confirmation", "receipt"),
            ("control", "复测 · 动作在前", folder / "confirmation", "landmarks"),
        ]
    else:
        plans = [("report", "独立回放", folder, model_dir)]
    reports = {}
    for key, label, data_dir, run in plans:
        data = assemble(data_dir, run)
        data["base"] = relative(data_dir) + "/"
        data["label"] = label
        reports[key] = data
    if bundle:
        for data_dir in [folder, folder / "confirmation"]:
            for name in PROFILES:
                a, b = [read(data_dir / run / (name + ".request.json")) for run in ("receipt", "landmarks")]
                order_a, order_b = (r["response_format"]["schema"].pop("required") for r in (a, b))
                ensure(order_a != order_b and sorted(order_a) == sorted(order_b), "output order")
                ensure(a == b, "order comparison must keep inputs and settings fixed")
    template = (HERE / "view/page.html").read_text()
    template = template.replace('href="evidence/', 'href="' + relative(folder) + "/")
    for doc in ("README.md", "PROTOCOL.md"):
        template = template.replace(f'href="{doc}"', f'href="{relative(HERE / doc)}"')
    text = template.replace("/*STYLE*/", (HERE / "view/ui.css").read_text())
    text = text.replace("/*SCRIPT*/", (HERE / "view/ui.js").read_text())
    content = json.dumps(reports, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    text = text.replace("PAYLOAD", content.replace("<", "\\u003c"))
    out.write_text(text, encoding="utf-8")
    print(
        out.name,
        len(reports), "configurations",
        sum(bool(x["result"]) for d in reports.values() for x in d["cases"].values()),
        "model runs",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", default=HERE / "evidence", type=Path)
    parser.add_argument("--out", default=HERE / "index.html", type=Path)
    parser.add_argument("--name", default="model")
    parser.add_argument("--measurements-only", action="store_true")
    parser.add_argument("--bundle", action="store_true", help="include every development and confirmation run")
    args = parser.parse_args()
    build(args.out, args.evidence, None if args.measurements_only else args.name, args.bundle)
