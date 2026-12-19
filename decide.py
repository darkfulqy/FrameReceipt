"""Run the pinned Spark model on receipts over an isolated loopback server."""

import argparse
import hashlib
import json
import os
import re
import shutil
import secrets
import socket
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

from audit import DECISIONS, HERE, dump, evaluate, parse, review
from record import PROFILES
from groups import GROUP_PROMPT, TIMELINE_PROMPT, LANDMARK_PROMPT, summarize, timeline, landmarks

MODEL = "XHToken/Spark-X2.6-4B-GGUF"
MODEL_FILE = "Spark-X2.6-4B-Q4_K_M.gguf"
REVISION = "0e4e6b12549606d1612300293597d7ed7bb285c4"
CHECKSUM = "91cb2811aebb47ac916aa619d27d4cdd7f4143106b7917accb8ead4cd7f5cbd9"
SEED = 314159
SCHEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": list(DECISIONS)},
        "frame": {"type": "integer", "minimum": 1, "maximum": 48},
        "ready_us": {"type": ["integer", "null"]},
        "explanation": {"type": "string", "maxLength": 140},
    },
    "additionalProperties": False,
    "required": ["action", "frame", "ready_us", "explanation"],
}
PROMPT = """你是离线采集台的记录员。实验员想知道本次短测能否跟上逐帧写盘节拍，
如果不行，先查采集调度、文件完整性还是写入频率。请阅读 CSV 回执及 SkillHub 的统计，
选择一个下一步动作、一条决定性的帧号和该帧的 ready_us 原值。用一句简短中文解释证据和建议。
只返回符合给定格式的 JSON。不得据此推断设备损坏、真实相机丢帧或未来的持续性能。

每组应有连续的 1 至 48 号。budget_us 是每帧预算，单位微秒。
start_lag_us 是从计划时点到开始写入的时长；ready_us 是从计划时点到刷盘返回的总时长。
read_ok=1 表示读回一致，0 表示异常。统计离群不等于超时，也不能只看平均值。
严格按以下优先顺序，只取第一个适用的规则：
1. 序号有缺失，选 REPEAT，frame 填第一个缺失编号，ready_us 填 null，不判定硬件快慢。
2. 有 read_ok=0，选 CHECK_DATA，填第一条读回异常，建议核对文件。
3. 逐行找第一条 ready_us 严格大于 budget_us 的回执，以这一行为证据，不要换成最慢的一行。
   若这一行 start_lag_us 也大于预算，选 CHECK_START，写入前已经迟到。
   否则选 REDUCE_RATE，写入和刷盘返回时越过期限，建议降频复测。
4. 前三项都不存在才选 SAMPLE_OK。此时引用 ready_us 最大的一行，若并列用最早的帧。
所有数字只能从输入中选取。解释用中文，限制在 80 个汉字左右。"""
HTTP = build_opener(ProxyHandler({}))


def model_request(packet, mode="rows", evidence_first=False):
    if mode not in {"rows","groups","timeline","landmarks"}:
        raise ValueError("Unknown input mode")
    if mode == "groups":
        packet = summarize(packet)
    if mode == "timeline":
        packet = timeline(packet)
    if mode == "landmarks":
        packet = landmarks(packet)
    prompt = {"rows": PROMPT, "groups": GROUP_PROMPT, "timeline": TIMELINE_PROMPT, "landmarks": LANDMARK_PROMPT}[mode]
    schema = SCHEMA
    if evidence_first:
        order = ["frame", "ready_us", "explanation", "action"]
        schema = dict(SCHEMA, properties={key: SCHEMA["properties"][key] for key in order}, required=order)
    return dict(
        model="spark-local",
        messages=[
            {"role": "system", "content": prompt},
            {"role": "user", "content": json.dumps(packet, ensure_ascii=False, indent=2)},
        ],
        response_format={"type": "json_object", "schema": schema},
        temperature=0,
        seed=SEED,
        top_p=1,
        top_k=1,
        max_tokens=340,
        chat_template_kwargs={"enable_thinking": False},
        stream=False,
        cache_prompt=False,
    )


def verify(answer, facts):
    """Only validated structured fields influence the panel. Model text is for review."""
    if not isinstance(answer, dict):
        return {"action": False, "frame": False, "ready_us": False}
    return {
        k: type(answer.get(k)) is type(facts[k]) and k in answer and answer[k] == facts[k]
        for k in ("action", "frame", "ready_us")
    }


@contextmanager
def local_model(model, log, gpu_layers):
    path = Path(model).expanduser().resolve(strict=True)
    if path.stat().st_size != 3543441312:
        raise ValueError("Unexpected model size")
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != CHECKSUM:
            raise ValueError("Model SHA-256 mismatch")
    exe = shutil.which("llama-server")
    if not exe:
        raise FileNotFoundError("llama-server")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    flags = [
        "--offline",
        "--no-webui",
        "-lv", "4",
        "--ctx-size",
        "4096",
        "--parallel",
        "1",
        "--threads",
        "6",
        "-ngl",
        str(gpu_layers),
        "--jinja",
        "--reasoning",
        "off",
        "--alias",
        "spark-local",
    ]
    url = f"http://127.0.0.1:{port}"
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="spark-check-") as work, log.open("w") as output:
        env = {
            "HOME": work,
            "PATH": os.environ["PATH"],
            "LANG": "en_US.UTF-8",
            "TMPDIR": work,
            "HF_HUB_OFFLINE": "1",
            "HTTPS_PROXY": "http://127.0.0.1:1",
            "HTTP_PROXY": "http://127.0.0.1:1",
            "NO_PROXY": "127.0.0.1",
        }
        version = subprocess.run(
            [exe, "--version"], env=env, capture_output=True, text=True, check=True
        )
        version_text = version.stdout + version.stderr
        token = secrets.token_hex(24)
        key = Path(work) / "local.key"
        key.write_text(token + "\n")
        key.chmod(0o600)
        process = subprocess.Popen(
            [exe, "-m", path, "--host", "127.0.0.1", "--port", str(port), "--api-key-file", key, *flags],
            cwd=work,
            env=env,
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        try:
            while time.monotonic() - start < 160:
                if process.poll() is not None:
                    raise RuntimeError(
                        "Local model could not start. Inspect the private server log."
                    )
                try:
                    with HTTP.open(url + "/health", timeout=1) as r:
                        if json.load(r).get("status") == "ok":
                            break
                except OSError:
                    time.sleep(0.15)
            else:
                raise TimeoutError("llama-server startup")
            runtime = dict(
                model=MODEL,
                file=MODEL_FILE,
                revision=REVISION,
                sha256=CHECKSUM,
                size=path.stat().st_size,
                flags=flags,
                transport="127.0.0.1 only",
                version=next(
                    (
                        line
                        for line in version_text.splitlines()
                        if line.startswith("version:")
                    ),
                    "see build manifest",
                ),
                load_seconds=round(time.monotonic() - start, 3),
            )
            print(
                "Spark",
                runtime["version"],
                "ready in",
                runtime["load_seconds"],
                "seconds",
                flush=True,
            )
            yield url, runtime, token
        finally:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def run(args):
    root = args.evidence
    out = root / args.name
    if (
        out.parent.resolve() != root.resolve()
        or out.name in {"analysis", "traces"}
        or out.is_symlink()
    ):
        raise ValueError("Pick a new child directory for the results")
    if out.exists() and any(out.iterdir()):
        raise FileExistsError("Use a different --name to keep the previous raw responses")
    out.mkdir(parents=True, exist_ok=True)
    with local_model(args.model, args.private_log, args.gpu_layers) as (url, runtime, token):
        runtime["packet_mode"] = args.packet
        runtime["evidence_first"] = args.evidence_first
        dump(out / "runtime.json", runtime)
        results = []
        for name, fps in PROFILES.items():
            packet = json.loads((root / "analysis" / (name + ".input.json")).read_text())
            trace = (root / "traces" / (name + ".csv")).read_bytes()
            rows = parse(trace)
            skill = json.loads((root / "analysis" / (name + ".skill.json")).read_text())
            if (
                skill["input_sha256"] != hashlib.sha256(trace).hexdigest()
                or review(skill, rows, 1_000_000 // fps) != packet
            ):
                raise ValueError(
                    "Skill and model inputs must be derived from the current receipts"
                )
            facts = evaluate(rows, 1_000_000 // fps)
            if facts != json.loads((root / "analysis" / (name + ".check.json")).read_text()):
                raise ValueError("Audit is stale")
            query = model_request(packet, args.packet, args.evidence_first)
            dump(out / (name + ".request.json"), query)
            request = Request(
                url + "/v1/chat/completions",
                data=json.dumps(query, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json", "Authorization":"Bearer "+token},
            )
            start = time.monotonic()
            with HTTP.open(request, timeout=150) as response:
                whole = json.load(response)
            latency = round(1000 * (time.monotonic() - start), 2)
            choice = whole["choices"][0]
            text = choice["message"].get("content") or ""
            (out / (name + ".raw.txt")).write_text(text, encoding="utf-8")
            try:
                answer = json.loads(text)
            except json.JSONDecodeError:
                answer = {}
            match = verify(answer, facts)
            result = dict(
                case=name,
                latency_ms=latency,
                finish_reason=choice["finish_reason"],
                usage=whole.get("usage", {}),
                match=match,
                verified=all(match.values()) and choice["finish_reason"] == "stop",
                input_sha256=hashlib.sha256(trace).hexdigest(),
            )
            results.append(result)
            print(name, result["match"], latency, "ms", flush=True)
        dump(out / "results.json", results)
    lines = args.private_log.read_text(errors="replace").splitlines()
    proof = [
        line.strip()
        for line in lines
        if re.search(
            r"offloaded \d+/\d+ layers|GPU name:|model ftype\s*=|model params\s*=|using device Metal|model loaded$|model size\s*=",
            line,
        )
    ]
    safe = [
        x[:240]
        for x in proof
        if not re.search(r"/Users/|/private/|/home/|/tmp/|https?://|token=", x)
    ]
    (out / "backend.txt").write_text("\n".join(safe) + "\n")
    print(
        sum(row["verified"] for row in results),
        "/",
        len(results),
        "structured answers verified",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, default=os.getenv("SPARK_MODEL", MODEL_FILE))
    parser.add_argument("--evidence", type=Path, default=HERE / "evidence")
    parser.add_argument("--name", default="model")
    parser.add_argument("--packet", choices=("rows","groups","timeline","landmarks"), default="rows")
    parser.add_argument("--evidence-first", action="store_true", help="decode frame, delay and operator note before the decision code")
    parser.add_argument("--gpu-layers", type=int, default=99)
    parser.add_argument(
        "--private-log",
        type=Path,
        required=True,
        help="local server log outside shared folder",
    )
    run(parser.parse_args())
