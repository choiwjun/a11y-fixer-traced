"""Summarise runs/*.jsonl by version (the label without its trailing run letter): medians over runs.

    python tools/compare.py v1 v2
"""
import json
import pathlib
import re
import statistics
import sys

RUNS = pathlib.Path(__file__).resolve().parent.parent / "runs"


def runs_of(version: str) -> list[list[dict]]:
    out = []
    for f in sorted(RUNS.glob("*.jsonl")):
        if re.fullmatch(rf"{re.escape(version)}[a-z]?", f.stem):
            out.append([json.loads(l) for l in f.read_text().splitlines() if l.strip()])
    return out


def main(versions):
    pages = ["checkout", "newsletter"]
    print("| version | runs | page | fixed | steps | input tokens | seconds | tool errors |")
    print("|---|---|---|---|---|---|---|---|")
    for v in versions:
        rs = runs_of(v)
        for page in pages + ["both"]:
            rows = [[r for r in run if page in ("both", r["page"])] for run in rs]
            med = lambda f: statistics.median(sum(f(r) for r in run) for run in rows)
            fixed = "/".join(str(sum(r["before"] - r["after"] for r in run)) for run in rows)
            print(f"| {v} | {len(rs)} | {page} | {fixed} | {med(lambda r: r['steps']):g} | "
                  f"{med(lambda r: r['input_tokens']):,.0f} | {med(lambda r: r['seconds']):.1f} | "
                  f"{med(lambda r: r['tool_errors']):g} |")


if __name__ == "__main__":
    main(sys.argv[1:] or ["v1", "v2"])
