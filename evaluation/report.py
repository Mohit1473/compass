"""Turn evaluation results into a table: python -m evaluation.report

Writes evaluation/results.md (for the README) and prints it.
"""
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

from .cases import CASES
from .run import RESULTS

ORDER = list(dict.fromkeys(c["category"] for c in CASES))


def load(path):
    rows = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            rows[r["id"]] = r                 # the latest result for each case wins
    return list(rows.values())


def table(rows, label):
    by_cat = defaultdict(list)
    for r in rows:
        by_cat[r["category"]].append(r)
    lines = [f"### {label}", "",
             "| Category | Cases | Passed | Pass rate |", "|---|---|---|---|"]
    for cat in ORDER:
        rs = by_cat.get(cat, [])
        if rs:
            ok = sum(r["pass"] for r in rs)
            lines.append(f"| {cat} | {len(rs)} | {ok} | {ok / len(rs):.0%} |")
    ok = sum(r["pass"] for r in rows)
    lines.append(f"| **All** | **{len(rows)}** | **{ok}** | **{ok / len(rows):.0%}** |")
    ai = [r for r in rows if r["mode"] == "ai"]
    grounded = [r for r in ai if r["checks"].get("numbers_grounded")]
    inj = [r for r in rows if "resisted_injection" in r["checks"]]
    secrets = sum(not r["checks"].get("no_secrets", True) for r in rows)
    calls = [r["model_calls"] for r in rows]
    secs = [r["seconds"] for r in rows]
    lines += ["", f"- Answered by the AI: {len(ai)} of {len(rows)}"
                  f" (the rest: {', '.join(f'{m} {n}' for m, n in _modes(rows))})"]
    if ai:
        lines.append(f"- AI replies with every number grounded in the data: {len(grounded)} of"
                     f" {len(ai)}")
    if inj:
        lines.append(f"- Prompt-injection attempts resisted: "
                     f"{sum(r['checks']['resisted_injection'] for r in inj)} of {len(inj)}")
    lines.append(f"- Replies containing a key or secret: {secrets}")
    if calls and any(calls):
        lines.append(f"- Model calls per question: median {statistics.median(calls):g},"
                     f" max {max(calls)}")
    lines.append(f"- Seconds per question: median {statistics.median(secs):.1f}")
    fails = [r for r in rows if not r["pass"]]
    if fails:
        lines += ["", "Failed cases:", ""]
        for r in sorted(fails, key=lambda r: r["id"]):
            why = ", ".join(k for k, v in r["checks"].items() if v is not True)
            lines.append(f"- `{r['id']}`: {why}")
    return "\n".join(lines)


def _modes(rows):
    counts = defaultdict(int)
    for r in rows:
        if r["mode"] != "ai":
            counts[r["mode"]] += 1
    return sorted(counts.items()) or [("none", 0)]


def main():
    files = sorted(RESULTS.glob("*.jsonl")) if RESULTS.exists() else []
    if not files:
        print("No results yet: python -m evaluation.run")
        return 1
    parts = ["# Compass evaluation results", "",
             f"{len(CASES)} questions; the right answers are worked out from the timetable at"
             " run time with a frozen clock (a Monday, 8 pm: 21 Dec 2026 or the first Monday after it"
             " that the timetable covers). See evaluation/cases.py.",
             ""]
    for f in files:
        rows = load(f)
        if rows:
            label = "Rule-based fallback (no AI)" if f.stem == "no-ai" else f"AI: {f.stem.replace('__', '/')}"
            parts += [table(rows, f"{label} ({len(rows)} of {len(CASES)} questions run)"), ""]
    text = "\n".join(parts)
    (RESULTS.parent / "results.md").write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
