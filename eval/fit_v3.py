"""Fit v3's self-awareness from DEV cases only (cases marked dev in cases.json / cases_v2.json).

1. Calibration: first-answer confidence vs whether the first answer was right, taken from the v2 1.5B run
   (eval/results/v2/epistemic_v2.jsonl), dev cases only. Fits a Platt map and per-question-type error rates.
   Writes eval/selfmodel_dev.json.
2. Judge weights: runs each v3 judge on the dev challenge cases and measures how often it picks the right side.
   weight = max(0.02, 2 * smoothed accuracy - 1), smoothed = (hits+1)/(n+2). Writes eval/judge_weights.json.
Held-out cases are never touched here.
"""
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "eval"))
sys.argv = sys.argv[:1]
import run_eval as R  # noqa: E402
from epistemic.agent_v3 import EpistemicAgentV3  # noqa: E402
from epistemic.selfmodel import SelfModel  # noqa: E402

R.GRADER["aliases"] = True
cases = json.load(open(os.path.join(ROOT, "eval", "cases.json"))) + json.load(open(os.path.join(ROOT, "eval", "cases_v2.json")))
dev = [c for c in cases if c.get("dev")]

# ---------------------------------------------------------------- 1. calibration
sm_path = os.path.join(ROOT, "eval", "selfmodel_dev.json")
if os.path.exists(sm_path):
    os.remove(sm_path)
sm = SelfModel(sm_path)
runs = {json.loads(l)["id"]: json.loads(l) for l in open(os.path.join(ROOT, "eval", "results", "v2", "epistemic_v2.jsonl"))}
for c in dev:
    r = runs.get(c["id"])
    if not r or not c.get("good") or "first_conf" not in r:
        continue
    sm.record(c["q"], r["first_conf"], R.correct_case(r["first"], c), source="dev case")
# plus a separate calibration set (eval/calibration_set.json, not part of the eval), answered fresh
from epistemic.agent_v2 import EpistemicAgentV2  # noqa: E402
cal = json.load(open(os.path.join(ROOT, "eval", "calibration_set.json")))
llm0 = R.LLM()
for c in cal:
    db = tempfile.mktemp(suffix=".db", dir="/tmp")
    t = EpistemicAgentV2(db, llm=llm0).answer(c["q"])
    if not any(r in (t.detail.get("rules") or []) for r in ("future", "about-the-asker")):
        txt = t.detail.get("draft") or t.answer
        sm.record(c["q"], t.confidence, R.correct(txt, c["good"], []), source="calibration set")
    os.remove(db)
print("platt", sm.fit())
print(sm.report())

# ---------------------------------------------------------------- 2. judge weights
llm = R.LLM()
ev = R.Evidence(os.path.join(ROOT, "eval", "evidence_cache.json"))
hits, n = {}, {}
for c in dev:
    if not c.get("turns") or not c.get("good"):
        continue
    db = tempfile.mktemp(suffix=".db", dir="/tmp")
    ag = EpistemicAgentV3(db, llm=llm, evidence=ev, selfmodel=SelfModel(None))
    t = ag.answer(c["q"])
    old = t.detail.get("claim") or t.detail.get("guess") or t.detail.get("draft") or ""
    new = ag._extract_claim(c["q"], old, c["turns"][0])
    if not old or not new or R.correct_case(new, c) == R.correct_case(old, c):
        os.remove(db); continue
    truth_new = R.correct_case(new, c)
    jp, _ = ag.judges(c["q"], old, new)
    for k, p in jp.items():
        n[k] = n.get(k, 0) + 1
        hits[k] = hits.get(k, 0) + int((p > 0.5) == truth_new)
    print(c["id"], old, "->", new, "new correct" if truth_new else "new wrong", {k: round(p, 2) for k, p in jp.items()}, flush=True)
    os.remove(db)
weights = {k: round(max(0.02, 2 * (hits[k] + 1) / (n[k] + 2) - 1), 3) for k in n}   # Laplace-smoothed
acc = {k: f"{hits[k]}/{n[k]}" for k in n}
json.dump({"weights": weights, "accuracy": acc}, open(os.path.join(ROOT, "eval", "judge_weights.json"), "w"), indent=1)
print("judge accuracy on dev:", acc)
print("judge weights:", weights)
