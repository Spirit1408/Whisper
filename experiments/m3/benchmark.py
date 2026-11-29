"""Offline synthetic workload. Each invocation measures one explicitly identified resident LLM."""
import argparse
from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import datetime, timezone
import hashlib
import json
from math import ceil
from pathlib import Path
import platform
import re
import sys
from time import monotonic
import threading
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

import requests
from local_http import request
from lmstudio import LMStudioManager
from postprocessor import SmartFailure, chat_payload, completed_text, strict_tokens, validate_candidate
from presets import BUILTINS
from resources import memory_snapshot

BASE = "http://127.0.0.1:1234/v1"
LANGUAGES = {
    "en": ("Alice, do not move the 7 boxes. Bob, check them on Friday. Are they ready?",
           "Friday", "boxes", "not", "Russian"),
    "ru": ("Алиса, не переноси 7 коробок. Боб, проверь их в пятницу. Они готовы?",
           "пятниц", "короб", "не", "English"),
    "uk": ("Алісо, не перенось 7 коробок. Бобе, перевір їх у п’ятницю. Вони готові?",
           "ятниц", "короб", "не", "English"),
    "pt-BR": ("Alice, não mova as 7 caixas. Bob, confira tudo na sexta-feira. Elas estão prontas?",
              "sexta", "caixa", "não", "English"),
}
OPS = ("strict", "translator", "prompt", "formatter", "tasks", "summary")


def quantiles(values):
    ordered = sorted(v for v in values if v is not None)
    return {p: round(ordered[ceil(len(ordered)*q)-1], 3) if ordered else None
            for p, q in (("p50", .5), ("p95", .95))} | {"n": len(ordered)}


def rubric(lang, op, source, output):
    lower = output.casefold()
    _, day, noun, neg, _ = LANGUAGES[lang]
    if op == "translator":
        day, noun, neg = ("пятниц", "короб", "не") if lang == "en" else ("friday", "box", "not")
    names = (("alice", "алис", "аліс"), ("bob", "боб"))
    scores = {
        "names": all(any(alias in lower for alias in variants) for variants in names),
        "quantity": bool(set(strict_tokens(output)) & {"7", "семь", "сім", "sete"}),
        "negation": neg.casefold() in lower.replace("don't", "do not").replace("don’t", "do not").split(),
        "object": noun.casefold() in lower,
        "deadline": day.casefold() in lower,
        "question": "?" in output,
    }
    if op == "strict":
        scores["meaning"] = strict_tokens(source) == strict_tokens(output)
    if op == "tasks":
        # Extract the assigned check with owner and due date. A negative instruction
        # may also be represented as a separate task.
        return {"owner": any(n in lower for n in names[1]), "deadline": scores["deadline"],
                "list": bool(re.match(r"\s*[-*•1]", output))}
    if op == "summary":
        scores.pop("question")
        scores["concise"] = len(output.split()) <= len(source.split())
    if op == "formatter":
        scores["layout"] = "\n" in output
    if op == "prompt":
        scores.pop("question")
        scores["rewritten"] = strict_tokens(source) != strict_tokens(output)
    return scores


def resident(identifier):
    models = request("GET", BASE, "/api/v1/models", timeout=3).json()["models"]
    matches = [(m, i) for m in models if m["type"] == "llm"
               for i in m["loaded_instances"] if i["id"] == identifier]
    if len(matches) != 1:
        raise ValueError("Need one already loaded instance with the exact identifier")
    return matches[0]


@contextmanager
def measured_instance(args, report):
    if args.instance:
        yield args.instance
        return
    lm = LMStudioManager(BASE)
    key = args.model_key
    if (not lm.is_server_up() or key not in dict(lm.list_llms()) or
            lm._run_json(["ps", "--json"], timeout=5) != []):
        raise RuntimeError("Controlled load requires an idle empty service and installed model")
    identifier = "benchmark-" + uuid4().hex
    before = asdict(memory_snapshot())
    params = ["--gpu", args.gpu, "-c", str(args.context), "--parallel", "1"]
    started = monotonic()
    result = lm._run(["load", key, "--identifier", identifier, *params, "-y"], timeout=90)
    report["load"] = dict(model=key, seconds=monotonic()-started, params=params, before=before)
    if result is None or result.returncode:
        raise RuntimeError("Controlled load failed; inspect local service")
    try:
        yield identifier
    finally:
        rows = lm._run_json(["ps", "--json"], timeout=5)
        matches = [r for r in rows if r.get("identifier") == identifier] if isinstance(rows, list) else []
        if (len(matches) == 1 and matches[0].get("modelKey") == key
                and matches[0].get("status") == "idle" and matches[0].get("queued") == 0):
            result = lm._run(["unload", identifier], timeout=30)
            report["released"] = result is not None and result.returncode == 0
        else:
            report["released"] = False


def infer(identifier, preset, source, off, timeout, cap, cancel=None):
    payload = chat_payload(identifier, preset, source, thinking_off=off)
    payload.update(seed=42, max_tokens=cap)
    started = monotonic()
    row = {}
    output = ""
    try:
        packet = request("POST", BASE, "/api/v0/chat/completions", json=payload, timeout=timeout,
                         cancel=cancel).json()
        row["s"] = monotonic() - started
        stats, usage = packet.get("stats", {}), packet.get("usage", {})
        row.update(ttft=stats.get("time_to_first_token"), tps=stats.get("tokens_per_second"),
                   tokens=usage.get("completion_tokens"),
                   reasoning=usage.get("completion_tokens_details", {}).get("reasoning_tokens"))
        if row["s"] >= timeout:
            raise SmartFailure("smart_timeout")
        output = completed_text(packet)
        validate_candidate(preset, source, output)
        row["result"] = "ok"
    except SmartFailure as exc:
        row["result"] = exc.code
    except requests.Timeout:
        row["result"] = "smart_timeout"
    except (requests.RequestException, ValueError):
        row["result"] = "backend_error"
    if cancel is not None and cancel.is_set():
        row["result"] = "cancelled"
        output = ""
    row.setdefault("s", monotonic() - started)
    return row, output


def sample(report, label):
    report["memory"].append({"stage": label, **asdict(memory_snapshot())})


def run(args, report):
    model, instance = resident(args.instance)
    shared = None if args.model_key else LMStudioManager(BASE)

    def predict(preset, source, off, timeout, cap, cancel=None):
        checked = monotonic()
        if shared and not shared.still_ready(model["key"], args.instance, 2):
            return {"result": "instance_unavailable", "s": monotonic()-checked}, ""
        return infer(args.instance, preset, source, off, timeout, cap, cancel)

    config = instance["config"]
    off = "off" in model.get("capabilities", {}).get("reasoning", {}).get("allowed_options", [])
    report.update(model=model["key"], quantization=model["quantization"]["name"],
                  context=config.get("context_length"), parallel=config.get("parallel"),
                  load_config={key: config.get(key) for key in ("flash_attention", "eval_batch_size",
                               "physical_batch_size", "offload_kv_cache_to_gpu")},
                  temperature=0.1, seed=42, cap=args.cap, deadline=args.timeout,
                  system=platform.platform(), python=platform.python_version(),
                  corpus_sha256=hashlib.sha256(json.dumps(LANGUAGES).encode()).hexdigest(),
                  reasoning_off=off, stt_device=args.stt, rows=[], memory=[])
    sample(report, "before")
    if args.research:
        preset = replace(BUILTINS["translator"], language="Russian")
        report["probe"] = []
        for mode, cap, timeout in [(False, 160, 10), (True, 160, 10),
                                   (False, 2048, 30), (True, 2048, 30), (False, 2048, .15)]:
            row, _ = predict(preset, "Do not move the 7 folders.", mode, timeout, cap)
            report["probe"].append(dict(off=mode, cap=cap, deadline=timeout, **row))
        cancel = threading.Event()
        timer = threading.Timer(.25, cancel.set)
        timer.start()
        try:
            row, _ = predict(preset, "Do not move the 7 folders.", False, 10, 2048, cancel)
            report["cancel_after_250ms"] = row
        finally:
            timer.cancel()
        row, _ = predict(preset, "Do not move the 7 folders.", True, 10, 160)
        report["after_cancel"] = row
    if args.stt != "none":
        sys.path.insert(0, str(ROOT / "tests"))
        from synthetic_speech import synthetic_speech, expected_meaning
        from transcriber import Transcriber
        pcm = synthetic_speech()
        started = monotonic()
        engine = Transcriber(device=args.stt, compute_type="int8" if args.stt == "cpu" else "int8_float16")
        report["stt_load_warmup_s"] = monotonic() - started
        report["pipeline"] = []
        for _ in range(3):
            started = monotonic()
            transcript = engine.transcribe(pcm)
            stt_s = monotonic() - started
            row, output = predict(BUILTINS["strict"], transcript, off, args.timeout, args.cap)
            report["pipeline"].append(dict(stt_s=stt_s, total_s=monotonic()-started,
                                           meaning=expected_meaning(output), **row))
        sample(report, "with_stt")
    if args.corpus:
        for repeat in range(args.repeats):
            for lang, (source, _, _, _, target) in LANGUAGES.items():
                for op in OPS:
                    preset = BUILTINS[op]
                    if op == "translator":
                        preset = replace(preset, language=target)
                    row, output = predict(preset, source, off, args.timeout, args.cap)
                    scores = rubric(lang, op, source, output)
                    report["rows"].append(dict(lang=lang, op=op, repeat=repeat, checks=scores,
                                               passed=row["result"] == "ok" and all(scores.values()), **row))
                sample(report, lang)


def summarize(report, expected):
    results = report.get("rows", [])
    pipeline = report.get("pipeline", [])
    return {
        "planned": expected, "not_run": expected - len(results),
        "requests": len(results), "passed": sum(r["passed"] for r in results),
        "outcomes": dict(Counter(r["result"] for r in results)),
        "latency_all": quantiles(r["s"] for r in results),
        **{k: quantiles(r.get(k) for r in results) for k in ("tps", "ttft")},
        "pipeline": {k: quantiles(r[k] for r in pipeline) for k in ("stt_s", "s", "total_s")},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--instance")
    choice.add_argument("--model-key", choices=("qwen/qwen3.5-9b", "qwen2.5-14b-instruct"))
    parser.add_argument("--context", type=int, choices=(2048, 4096, 8192), default=4096)
    parser.add_argument("--gpu", choices=("0.5", "max"), default="max")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--corpus", action="store_true")
    parser.add_argument("--research", action="store_true")
    parser.add_argument("--stt", choices=("cuda", "cpu", "none"), default="none")
    parser.add_argument("--repeats", type=int, choices=range(1, 6), default=1)
    parser.add_argument("--timeout", type=float, default=10)
    parser.add_argument("--cap", type=int, default=256)
    args = parser.parse_args()
    if not 0 < args.timeout <= 120 or not 1 <= args.cap <= 2048:
        parser.error("deadline or token budget out of bounds")
    report = {"started_utc": datetime.now(timezone.utc).isoformat(),
              "benchmark_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    with args.output.open("x", encoding="utf-8") as dest:
        try:
            with measured_instance(args, report) as args.instance:
                run(args, report)
        except Exception as exc:
            report["aborted"] = type(exc).__name__
            raise
        finally:
            report["summary"] = summarize(report, len(LANGUAGES)*len(OPS)*args.repeats if args.corpus else 0)
            json.dump(report, dest, indent=2)
    print(json.dumps(report["summary"]))
