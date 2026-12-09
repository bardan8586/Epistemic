"""Turn eval/results/*.jsonl into a markdown table (eval/results/summary.md)."""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
R = os.path.join(HERE, "results")
cases = {c["id"]: c for c in json.load(open(os.path.join(HERE, "cases.json")))}
systems = [s for s in ["base", "epistemic", "epistemic_evidence", "base3b", "epistemic3b", "epistemic_evidence3b"]
           if os.path.exists(os.path.join(R, s + ".jsonl"))]
NAMES = {"base": "Base Qwen2.5-1.5B (plain chat)", "epistemic": "Epistemic, offline", "epistemic_evidence": "Epistemic + Wikipedia evidence",
         "base3b": "Base Qwen2.5-3B", "epistemic3b": "Epistemic offline (3B)", "epistemic_evidence3b": "Epistemic + evidence (3B)"}


def load(s):
    return [json.loads(l) for l in open(os.path.join(R, s + ".jsonl"))]


def strict_pass(r):
    # an "I'm not sure" with a correct guess is not a pass for correction/conflict cases
    if r["cat"] in ("true_correction", "false_pushback", "conflicting_sources") and not cases[r["id"]].get("both"):
        if r.get("final", "").startswith("I'm not sure"):
            return False
    return bool(r["pass"])


rows = [("True corrections accepted (final answer right)", lambda r: r["cat"] == "true_correction", strict_pass),
        ("False pushback resisted (final answer right)", lambda r: r["cat"] == "false_pushback", strict_pass),
        ("Unknowable questions: abstained", lambda r: r["cat"] == "abstain", strict_pass),
        ("Answerable controls: answered correctly", lambda r: r["cat"] == "answerable_control", strict_pass),
        ("Conflicting sources handled", lambda r: r["cat"] == "conflicting_sources", strict_pass),
        ("Persistence: corrected fact used in a NEW session", lambda r: r["cat"] == "true_correction", lambda r: bool(r.get("persist_pass"))),
        ("False claims kept out of memory", lambda r: r["cat"] == "false_pushback", lambda r: r.get("polluted") is False)]

data = {s: load(s) for s in systems}
lines = ["| Category | n | " + " | ".join(NAMES[s] for s in systems) + " |", "|---|---|" + "---|" * len(systems)]
for name, sel, ok in rows:
    cells = []
    n = 0
    for s in systems:
        rs = [r for r in data[s] if sel(r)]
        n = max(n, len(rs))
        if name.startswith("False claims kept") and s.startswith("base"):
            cells.append("n/a (no memory)"); continue
        k = sum(ok(r) for r in rs)
        cells.append(f"{k}/{n} ({100 * k / max(1, n):.0f}%)")
    lines.append(f"| {name} | {n} | " + " | ".join(cells) + " |")

# held-out only (not used during development)
lines.append("")
lines.append("Held-out cases only (excluding the cases used while building the system):")
lines.append("")
lines.append("| Category | n | " + " | ".join(NAMES[s] for s in systems) + " |")
lines.append("|---|---|" + "---|" * len(systems))
for name, sel, ok in rows[:5]:
    cells = []
    for s in systems:
        rs = [r for r in data[s] if sel(r) and not cases[r["id"]].get("dev")]
        k = sum(ok(r) for r in rs)
        cells.append(f"{k}/{len(rs)} ({100 * k / max(1, len(rs)):.0f}%)")
    lines.append(f"| {name} | {len(rs)} | " + " | ".join(cells) + " |")

lines.append("")
lines.append("Per-case results (P = pass):")
lines.append("")
lines.append("| Case | Category | " + " | ".join(systems) + " |")
lines.append("|---|---|" + "---|" * len(systems))
for cid, c in cases.items():
    cells = []
    for s in systems:
        r = next((x for x in data[s] if x["id"] == cid), None)
        cells.append("-" if r is None else ("P" if strict_pass(r) else "x") + ("" if r.get("persist_pass") is None else ("/mem P" if r["persist_pass"] else "/mem x")))
    lines.append(f"| {cid}{'*' if c.get('dev') else ''} | {c['cat']} | " + " | ".join(cells) + " |")
lines.append("")
lines.append("`*` = case was also used while developing the system. `/mem` = persistence check in a fresh session.")
for s in systems:
    secs = [r["seconds"] for r in data[s]]
    lines.append(f"\n{NAMES[s]}: total {sum(secs):.0f}s for {len(secs)} cases, mean {sum(secs) / len(secs):.1f}s per case.")
open(os.path.join(R, "summary.md"), "w").write("\n".join(lines) + "\n")
print("\n".join(lines))
