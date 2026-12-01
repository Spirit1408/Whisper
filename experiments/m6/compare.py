"""Pair the accepted M5 processor with the RC on one already installed local model."""
import argparse
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from holdout import measure
import benchmark

ROOT = Path(__file__).resolve().parents[2]


def compare(args):
    args.output.mkdir(parents=True, exist_ok=False)
    args.repeats, args.stt, args.cap, args.timeout = 2, "cuda", 256, 10
    args.corpus, args.research, args.gpu, args.context = True, False, "max", 4096
    lifecycle = {}
    with TemporaryDirectory() as scratch, benchmark.measured_instance(args, lifecycle) as instance:
        args.instance = instance
        path = Path(scratch) / "m5_processor.py"
        path.write_bytes(subprocess.check_output(["git", "show", "c44af7e:src/postprocessor.py"], cwd=ROOT))
        spec = spec_from_file_location("m5_processor", path)
        old = module_from_spec(spec)
        spec.loader.exec_module(old)
        # Both versions report the same technical failure codes to the benchmark.
        old.SmartFailure = benchmark.SmartFailure
        import postprocessor
        for label, processor in (("before", old), ("rc", postprocessor)):
            with patch.multiple(benchmark, chat_payload=processor.chat_payload,
                                validate_candidate=processor.validate_candidate):
                report = {}
                benchmark.run(args, report)
                report["summary"] = benchmark.summarize(report, 48)
                for name, data in ((label, report), ("control-" + label, measure(instance))):
                    with (args.output / (name + ".json")).open("x", encoding="utf-8") as out:
                        json.dump(data, out, ensure_ascii=True)
                print(label, report["summary"], flush=True)
    print("Dedicated test instance released:", lifecycle.get("released", "existing instance"))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    group = cli.add_mutually_exclusive_group(required=True)
    group.add_argument("--instance")
    group.add_argument("--model-key", choices=("qwen2.5-14b-instruct", "qwen/qwen3.5-9b"))
    cli.add_argument("output", type=Path)
    compare(cli.parse_args())
