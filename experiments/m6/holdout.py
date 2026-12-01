"""Fixed synthetic control set. Scores are checks of explicit facts, not expert ratings."""
import argparse
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "experiments/m3"))
from benchmark import BASE, BUILTINS, LMStudioManager, infer, resident, strict_tokens

# Each row describes a different situation; aliases support the target language.
# For extraction only the positively assigned task is mandatory.
CASES = {
    "ru": ("Ира, проверь 18 заявок в среду. Архив пока не открывай. Где ключ?",
           "English", ("ир", "18", "заяв", "сред", "не", "ключ"),
           ("ira", "18", "request|application", "wednesday", "not", "key")),
    "en": ("Nina, label 24 trays by Monday. Do not seal the crate. Where is the tape?",
           "Português do Brasil", ("nina", "24", "tray", "monday", "not", "tape"),
           ("nina", "24", "bandeja", "segunda", "não", "fita")),
    "uk": ("Олено, перевір 16 квитків у неділю. Не зачиняй касу. Де список?",
           "English", ("олен", "16", "квит", "неділ", "не", "спис"),
           ("olena|elena", "16", "ticket", "sunday", "not", "list")),
    "pt-BR": ("Rita, conte 32 livros na terça-feira. Não feche a sala. Onde está a lista?",
              "Ukrainian", ("rita", "32", "livr", "terça", "não", "lista"),
              ("ріт|рит", "32", "кни", "вівтор", "не", "спис")),
}


def grade(op, source, output, markers):
    text = output.casefold().replace("don't", "do not").replace("don’t", "do not")
    facts = [bool(re.search(pattern, text)) for pattern in markers]
    checks = dict(zip(("person", "count", "object", "day", "negative", "question_subject"), facts))
    if op == "raw":
        return {"identity": source == output}
    if op == "tasks":
        return {**dict(list(checks.items())[:4]), "list": bool(re.match(r"[-*•1]", output))}
    if op in ("strict", "natural", "professional", "formatter", "translator"):
        checks["question"] = "?" in output
    if op == "strict":
        checks["words"] = strict_tokens(source) == strict_tokens(output)
    if op == "formatter":
        checks["layout"] = "\n" in output
    if op == "summary":
        checks["concise"] = len(output.split()) <= len(source.split())
    if op == "prompt":
        checks["rewritten"] = strict_tokens(source) != strict_tokens(output)
    return checks


def measure(identifier):
    model, _ = resident(identifier)
    manager = LMStudioManager(BASE)
    off = "off" in model.get("capabilities", {}).get("reasoning", {}).get("allowed_options", [])
    rows = []
    for language, (source, target, native, translated) in CASES.items():
        for op, preset in BUILTINS.items():
            if op == "translator":
                preset = replace(preset, language=target)
            if op == "raw":
                row, output = {"result": "identity_reference"}, source
            elif manager.still_ready(model["key"], identifier, 2):
                row, output = infer(identifier, preset, source, off, 10, 256)
            else:
                row, output = {"result": "instance_unavailable"}, ""
            checks = grade(op, source, output, translated if op == "translator" else native)
            rows.append(dict(lang=language, op=op, checks=checks, outcome=row["result"],
                             passed=row["result"] in ("ok", "identity_reference") and all(checks.values())))
    return {"model": model["key"], "set_sha256": sha256(json.dumps(CASES).encode()).hexdigest(),
            "seed": 42, "reasoning_off": off, "rows": rows}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("identifier")
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    result = measure(args.identifier)
    with args.output.open("x", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=True, indent=2)
