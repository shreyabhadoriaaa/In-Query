"""Stage 5 evaluation: Clarification Precision + Execution Accuracy.

Usage:  python -m eval.benchmark
Add more cases to eval/cases.json (keep clear and ambiguous prompts balanced).
"""
import json
import uuid
from pathlib import Path

from app.executor import PostgresExecutor
from app.llm import HTTPLLM
from app.pipeline import Pipeline


def norm(rows):
    return sorted(tuple(round(v, 2) if isinstance(v, float) else v for v in r) for r in rows)


def main():
    cases = json.loads((Path(__file__).parent / "cases.json").read_text())
    ex = PostgresExecutor()
    pipe = Pipeline(HTTPLLM(), ex)
    tp = fp = fn = tn = 0
    exec_ok = exec_total = 0

    for c in cases:
        sid = str(uuid.uuid4())
        r1 = pipe.handle(sid, c["prompt"])
        asked = r1.type == "clarification"
        if c["ambiguous"]:
            tp += asked; fn += (not asked)
        else:
            fp += asked; tn += (not asked)
        final = r1
        if asked and c.get("reply"):
            final = pipe.handle(sid, c["reply"])
        exec_total += 1
        if final.type == "answer":
            _, gold = ex.run(c["gold_sql"])
            exec_ok += norm(final.rows) == norm(gold)
        print(f"[{'OK ' if final.type == 'answer' else 'ERR'}] asked={asked} expected={c['ambiguous']} :: {c['prompt']}")

    prec = tp / (tp + fp) if tp + fp else 1.0
    rec = tp / (tp + fn) if tp + fn else 1.0
    print(f"\nClarification precision: {prec:.0%}  recall: {rec:.0%}  (unnecessary interruptions: {fp})")
    print(f"Execution accuracy: {exec_ok}/{exec_total} = {exec_ok / exec_total:.0%}")


if __name__ == "__main__":
    main()
