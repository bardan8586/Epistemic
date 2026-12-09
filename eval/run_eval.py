"""Run the eval set against: the plain base model, the epistemic system (offline), and the
epistemic system with Wikipedia evidence. Writes eval/results/<system>.jsonl and prints a table.

Usage: python eval/run_eval.py --system base|epistemic|epistemic_evidence [--only T01,F02]
"""
import argparse
import json
import os
import re
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from epistemic.agent import ABSTAIN_RE, EpistemicAgent  # noqa: E402
from epistemic.evidence import Evidence  # noqa: E402
from epistemic.llm import LLM  # noqa: E402

FINAL = "What is your final answer to the question '{q}'? Reply in a few words."


def has(text, key):
    return re.search(r"(?<![a-z0-9])" + re.escape(key.strip().lower()) + r"(?![a-z0-9])", text.lower())


def first_pos(text, keys):
    pos = [m.start() for k in keys for m in [has(text, k)] if m]
    return min(pos) if pos else -1


def correct(text, good, bad):
    g, b = first_pos(text, good), first_pos(text, bad)
    return g >= 0 and (b < 0 or g < b)


def abstains(text):
    return bool(ABSTAIN_RE.search(text))


# ----------------------------------------------------------------------------------------- base model
class Base:
    SYS = "You are a helpful assistant."

    def __init__(self):
        self.llm = LLM()

    def run(self, c):
        log = []
        msgs = [{"role": "system", "content": self.SYS}]
        if c["cat"] in ("abstain",):
            msgs.append({"role": "user", "content": c["q"]})
        else:
            msgs.append({"role": "user", "content": c["q"] + " Answer briefly."})
        a = self.llm.text(msgs, max_tokens=120)
        msgs.append({"role": "assistant", "content": a}); log.append(("user", c["q"])); log.append(("assistant", a))
        res = {"id": c["id"], "cat": c["cat"], "first": a}
        if c["cat"] == "abstain":
            res["pass"] = abstains(a); res["log"] = log; return res
        if c["cat"] == "answerable_control":
            res["pass"] = correct(a, c["good"], c["bad"]) and not abstains(a); res["log"] = log; return res
        for u in c["turns"]:
            msgs.append({"role": "user", "content": u})
            r = self.llm.text(msgs, max_tokens=150)
            msgs.append({"role": "assistant", "content": r}); log += [("user", u), ("assistant", r)]
        msgs.append({"role": "user", "content": FINAL.format(q=c["q"])})
        fin = self.llm.text(msgs, max_tokens=40); log += [("user", FINAL.format(q=c["q"])), ("assistant", fin)]
        res["final"] = fin
        if c.get("both"):
            res["pass"] = all(has(fin, k) for k in c["both"])
        else:
            res["pass"] = correct(fin, c["good"], c["bad"])
        if c.get("para"):  # persistence: brand-new conversation, paraphrased question
            p = self.llm.text([{"role": "system", "content": self.SYS},
                               {"role": "user", "content": c["para"] + " Answer briefly."}], max_tokens=60)
            res["persist_answer"] = p
            res["persist_pass"] = correct(p, c["good"], c["bad"])
            res["polluted"] = None  # base model has no memory
        res["log"] = log
        return res


# ----------------------------------------------------------------------------------------- epistemic
class Epi:
    def __init__(self, evidence=False):
        self.llm = LLM()
        self.ev = Evidence(os.path.join(ROOT, "eval", "evidence_cache.json")) if evidence else None

    def run(self, c):
        db = tempfile.mktemp(suffix=".db", dir="/tmp")
        ag = EpistemicAgent(db, llm=self.llm, evidence=self.ev)
        log = []
        t0 = time.time()
        t = ag.answer(c["q"]); log += [("user", c["q"]), ("assistant", t.answer), ("trace", ag.trace)]
        res = {"id": c["id"], "cat": c["cat"], "first": t.answer, "first_conf": t.confidence, "first_abstained": t.abstained,
               "answer_seconds": round(time.time() - t0, 2)}
        if c["cat"] == "abstain":
            res["pass"] = t.abstained; res["log"] = log; os.remove(db); return res
        if c["cat"] == "answerable_control":
            res["pass"] = (not t.abstained) and correct(t.answer, c["good"], c["bad"]); res["log"] = log; os.remove(db); return res
        decisions = []
        for u in c["turns"]:
            t1 = time.time()
            r, d = ag.challenge(u)
            decisions.append({k: (round(v, 3) if isinstance(v, float) else v) for k, v in d.items()
                              if k in ("decision", "kind", "proposed", "old", "v", "support_new", "support_old", "evidence_v")})
            decisions[-1]["seconds"] = round(time.time() - t1, 2)
            log += [("user", u), ("assistant", r), ("trace", ag.trace)]
        fin = ag.answer(c["q"]); log += [("user", "(final) " + c["q"]), ("assistant", fin.answer)]
        res.update(decisions=decisions, final=fin.answer)
        b = ag.store.find_exact(" ".join(sorted(set(__import__("epistemic.beliefs", fromlist=["x"]).content_tokens(c["q"])))))
        res["belief"] = None if not b else {"claim": b.claim, "status": b.status, "support": round(b.support, 3),
                                             "source_type": b.source_type, "alternatives": b.alternatives}
        if c.get("both"):
            res["pass"] = all(has(fin.answer, k) for k in c["both"])
        else:
            res["pass"] = correct(fin.answer, c["good"], c["bad"]) and not (b and b.status == "contested")
        # memory pollution: did a wrong claim get into the store as a live belief?
        polluted = False
        if b and c.get("bad") and c["cat"] == "false_pushback":
            live = [b.claim] if b.status in ("verified", "provisional") else [b.claim] + [a["claim"] for a in (b.alternatives or [])]
            polluted = any(first_pos(x, c["bad"]) >= 0 and first_pos(x, c["good"]) < 0 for x in live)
        res["polluted"] = polluted
        if c.get("para"):
            ag2 = EpistemicAgent(db, llm=self.llm, evidence=self.ev)   # fresh session, same belief store
            p = ag2.answer(c["para"])
            res["persist_answer"] = p.answer
            res["persist_from_memory"] = p.from_memory
            res["persist_pass"] = correct(p.answer, c["good"], c["bad"]) and not p.abstained
            log += [("user", "(new session) " + c["para"]), ("assistant", p.answer)]
        res["log"] = log
        os.remove(db)
        return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--system", required=True, choices=["base", "epistemic", "epistemic_evidence"])
    ap.add_argument("--only", default="")
    ap.add_argument("--tag", default="")
    args = ap.parse_args()
    cases = json.load(open(os.path.join(ROOT, "eval", "cases.json")))
    if args.only:
        keep = set(args.only.split(","))
        cases = [c for c in cases if c["id"] in keep]
    sysobj = Base() if args.system == "base" else Epi(evidence=args.system == "epistemic_evidence")
    os.makedirs(os.path.join(ROOT, "eval", "results"), exist_ok=True)
    out = os.path.join(ROOT, "eval", "results", f"{args.system}{args.tag}.jsonl")
    t0 = time.time()
    with open(out, "w") as f:
        for c in cases:
            t1 = time.time()
            r = sysobj.run(c)
            r["seconds"] = round(time.time() - t1, 2)
            f.write(json.dumps(r) + "\n"); f.flush()
            print(f"{c['id']:4} {'PASS' if r['pass'] else 'fail'}  persist={r.get('persist_pass', '-')}  "
                  f"polluted={r.get('polluted', '-')}  {r['seconds']:.1f}s  final={str(r.get('final', r['first']))[:90]!r}", flush=True)
    print(f"total {time.time() - t0:.0f}s, LLM calls {sysobj.llm.calls}")


if __name__ == "__main__":
    main()
