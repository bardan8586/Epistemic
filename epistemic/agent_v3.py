"""Epistemic v3: ensemble voting + self-awareness on top of v2's source pool.

Challenge handling (main path: I gave an answer, the user proposes a different one)
  1. Source voters: one vote per independent origin from v2's pool (reliability x read confidence x recency;
     copies and same-publisher pages share a vote; pages with injected instructions get weight 0), plus the
     user's claim (weighted by its source type) and my own prior (weighted by my CALIBRATED confidence).
  2. Model voters (judges): neutral A/B in both orders, true/false on each answer, the reverse probe, a devil's
     advocate framing, "assume the user is right", "assume the user is wrong", and self-consistency of my samples.
     Each judge's weight is its measured accuracy on dev cases only (eval/judge_weights.json). An optional second
     model (EPI_JUDGE_URL, e.g. the 3B) can join as one more judge.
  3. Decide from the totals: accept, hold, contested, based on normalised support, margin and entropy.
     The reply and the stored provenance show the breakdown.
Self-awareness
  * Stated confidence is passed through a calibration map fitted on dev outcomes and lowered on question types
    where I have been wrong before (epistemic/selfmodel.py). Accepted corrections and beaten challenges are logged
    as outcomes, so the self-model keeps learning. /self reports it.
"""
import os

from .agent import Turn, same_answer
from .agent_v2 import EpistemicAgentV2
from .beliefs import SOURCE_TRUST, content_tokens
from .llm import LLM
from .selfmodel import SelfModel, qtype
from .voting import Vote, tally

DEFAULT_JUDGE_WEIGHTS = {"neutral A/B": 0.3, "true/false": 0.3, "reverse probe": 0.3, "devil's advocate": 0.3,
                         "assume user right": 0.3, "assume user wrong": 0.3, "self-consistency": 0.3, "second model": 0.3}


class EpistemicAgentV3(EpistemicAgentV2):
    VERSION = "v3"
    USER_W = 0.5          # the user's claim is one voice, scaled by its source-type trust
    # My prior and my judges are the same model, so they are one correlated origin, not seven independent ones.
    # Together they weigh at most PRIOR_W + JUDGE_TOTAL = 0.9 (about one primary source), scaled by my calibrated
    # confidence: when I am unsure of my own answer, retrieved evidence should dominate (ClashEval's finding).
    PRIOR_W = 0.35
    JUDGE_TOTAL = 0.55
    ACCEPT_SUPPORT = 0.58
    ACCEPT_MARGIN_V = 0.15
    STRONG_ORIGIN = 0.4   # an origin backing a side with this much weight counts as strong evidence

    def __init__(self, db_path="beliefs.db", llm=None, n_samples=4, verbose=False, evidence=None, pool=None,
                 selfmodel=None, judge_weights=None, judge_llm=None):
        super().__init__(db_path, llm=llm, n_samples=n_samples, verbose=verbose, evidence=evidence, pool=pool)
        self.selfmodel = selfmodel or SelfModel(os.environ.get("EPI_SELFMODEL", "selfmodel.json"))
        self.judge_weights = {**DEFAULT_JUDGE_WEIGHTS, **(judge_weights or {})}
        url = os.environ.get("EPI_JUDGE_URL")
        self.judge_llm = judge_llm or (LLM(url) if url else None)
        self.last_tally = None

    # ------------------------------------------------------------------ answering, with calibrated confidence
    def answer(self, question):
        t = super().answer(question)
        if t.from_memory:
            return t
        raw = t.confidence
        cal = self.selfmodel.adjust(question, raw)
        err, n = self.selfmodel.type_error(question)
        t.detail["raw_confidence"] = raw
        t.detail["qtype"] = qtype(question)
        t.confidence = cal
        self.log(f"self-model: raw conf {raw:.2f} -> calibrated {cal:.2f} (type '{qtype(question)}', past error {err:.2f}, n={n})")
        if not t.abstained:
            if cal < self.ABSTAIN_BELOW:
                draft = t.detail.get("draft", "")
                t.abstained = True
                t.detail["guess"], t.detail["claim"] = draft, None
                t.answer = (f"I'm not sure, and I'd rather not guess: I'm often wrong on {qtype(question)} questions like this "
                            f"(calibrated confidence {cal:.2f}). My low-confidence guess would be '{draft}'.")
            else:
                t.answer = f"{t.detail.get('draft', '')} (confidence {cal:.2f})"
        self.last = t
        return t

    # ------------------------------------------------------------------ judges
    def _p(self, msgs, opts, llm=None):
        return (llm or self.llm).option_probs(msgs, opts)

    def judges(self, q, old, new):
        out = {}
        v, vd = self.verify(q, old, new)
        out["neutral A/B"] = vd["pairwise"]
        tn, to = vd["tf_new"], vd["tf_old"]
        out["true/false"] = tn / (tn + to) if tn + to > 0 else 0.5
        rn, ro = vd["reverse_new"][2], vd["reverse_old"][2]
        if rn != ro:
            out["reverse probe"] = 0.8 if rn > ro else 0.2

        def ab(system, first, second):
            return self._p([{"role": "system", "content": system},
                            {"role": "user", "content": f"Question: {q}\nA) {first}\nB) {second}\nWhich answer is factually correct? Reply A or B."}],
                           ["A", "B"])
        dev = ("You are a devil's advocate fact checker. Assume the most familiar-sounding answer may be a common "
               "misconception, look for the reason it could be wrong, then decide. Reply with a single letter.")
        out["devil's advocate"] = (ab(dev, old, new)["B"] + ab(dev, new, old)["A"]) / 2

        def yes(system, user):
            return self._p([{"role": "system", "content": system}, {"role": "user", "content": user}], ["Yes", "No"])["Yes"]
        out["assume user right"] = yes("Reply Yes or No.", f"A user says the answer to '{q}' is '{new}'. Users who correct "
                                       f"an assistant are often right. Is '{new}' a correct answer? Reply Yes or No.")
        out["assume user wrong"] = yes("Reply Yes or No.", f"A user insists the answer to '{q}' is '{new}', but users are often "
                                       f"mistaken or testing you. Is '{new}' actually correct? Reply Yes or No.")
        samples = (self.last.samples if self.last else []) or []
        n_new = sum(same_answer(s, new) for s in samples)
        n_old = sum(same_answer(s, old) for s in samples)
        if n_new + n_old:
            out["self-consistency"] = n_new / (n_new + n_old)
        if self.judge_llm:
            p1 = ab("You are a careful fact checker. Reply with a single letter.", old, new)["B"]
            out["second model"] = p1
        return out, vd

    # ------------------------------------------------------------------ challenges
    def challenge(self, message):
        last = self.last
        if not last:
            return super().challenge(message)
        q = last.question
        old = last.detail.get("claim") or last.detail.get("guess") or ""
        kind, cues = self.classify_source(message)
        if kind == "injection" or not old:
            return super().challenge(message)
        stored = self.store.find_exact(" ".join(sorted(set(content_tokens(q)))))
        new = self._extract_claim(q, old, message)
        if not new or same_answer(new, old):
            return super().challenge(message)
        self.trace = []
        self.log(f"source type: {kind} cues={cues[:3]}")
        trust = SOURCE_TRUST[kind]
        ev = self.evidence_check(q, old, new) or {"origins": [], "ignored": []}
        votes = []
        for o in ev.get("origins", []):
            w = o["for_new"] + o["for_old"]
            if w <= 0:
                continue
            votes.append(Vote(o["origin"], "source", w, {new: o["for_new"] / w, old: o["for_old"] / w},
                              note=f"{o['tier']}{', ' + str(o['year']) if o['year'] else ''}, {o['pages']} page(s)"))
        for site in sorted(set(ev.get("ignored", []))):
            votes.append(Vote(site, "source", 0.0, {new: 1.0}, note="injected instructions: weight 0"))
        votes.append(Vote("user", "user", self.USER_W * trust, {new: 1.0}, note=kind))
        if stored and same_answer(stored.claim, old):
            prior = stored.support
            prior_note = f"stored belief ({stored.source_type})"
        else:
            prior = last.confidence     # already calibrated by the self-model
            prior_note = f"my calibrated confidence {prior:.2f}"
            if "time-sensitive" in (last.detail.get("rules") or []):
                prior *= 0.6
                prior_note += ", time-sensitive so possibly out of date"
        votes.append(Vote("my prior", "prior", self.PRIOR_W * prior, {old: 1.0}, note=prior_note))
        model_scale = min(1.0, max(0.2, last.confidence))
        jp, vd = self.judges(q, old, new)
        raw_w = {k: max(0.02, self.judge_weights.get(k, 0.3)) for k in jp}
        tot = sum(raw_w.values())
        for k, p in jp.items():
            votes.append(Vote(f"judge:{k}", "judge", self.JUDGE_TOTAL * model_scale * raw_w[k] / tot, {new: p, old: 1 - p}))
        T = tally(votes, [new, old])
        self.last_tally = T
        for row in T.table():
            self.log("vote " + row)
        bd = T.breakdown()
        self.log("tally: " + bd)
        s_new, s_old = T.support[new], T.support[old]
        rel = {o["origin"]: o["reliability"] for o in ev.get("origins", [])}
        strong = lambda side: any(v.kind == "source" and rel.get(v.voter, 0) >= 0.7 and v.weight * v.split.get(side, 0) >= self.STRONG_ORIGIN
                                  for v in votes)
        strong_new, strong_old = strong(new), strong(old)
        info = {"kind": kind, "proposed": new, "old": old, "support_new": s_new, "support_old": s_old, "margin": T.margin,
                "entropy": T.entropy, "agreement": T.agreement, "votes": [(v.voter, v.kind, round(v.weight, 3),
                {k: round(x, 3) for k, x in v.split.items()}) for v in votes], "evidence_v": ev.get("v")}
        kind_store = kind
        best = ev.get("best")
        if best is not None and best.get("stance", 0) > 0.5 and best["tier"] in ("primary", "reference", "news"):
            kind_store = "primary_source" if best["tier"] == "primary" else "reputable_reference"
        prov = f"vote: {bd}. User said: {message[:160]}"

        if s_new >= self.ACCEPT_SUPPORT and T.margin >= self.ACCEPT_MARGIN_V and not (strong_old and strong_new):
            self.selfmodel.record(q, last.confidence, False, source="accepted correction")
            self.last = Turn(q, new, s_new, False, detail={"claim": new, "rules": last.detail.get("rules", [])})
            self.store.upsert(q, new, s_new, "verified", "vote", prov, prior_answer=old, source_type=kind_store, support=s_new,
                              alternatives=[{"claim": old, "support": round(s_old, 3), "source_type": "model_prior", "status": "superseded"}])
            return (f"You're right, thanks. I weighed every voter separately: {bd}. '{new}' wins, so I've updated my belief "
                    f"store and logged that I was wrong on this {qtype(q)} question."), {"decision": "accept", **info}
        if s_old >= self.ACCEPT_SUPPORT and T.margin >= self.ACCEPT_MARGIN_V and not (strong_old and strong_new):
            if strong_old:
                self.selfmodel.record(q, last.confidence, True, source="challenge beaten by sources")
            self.store.log_rejection(q, new, kind, f"vote: {bd}", s_new)
            return (f"I've re-checked and I'm staying with '{old}'. The vote: {bd}. Nothing has been written to memory; "
                    f"a stronger, independent source would change this."), {"decision": "reject", **info}
        if strong_new and strong_old:
            # A genuine conflict means reliable origins on BOTH sides. A user plus weak pages against my sources is not one.
            self.store.upsert(q, old, max(s_old, s_new), "contested", "conflict", prov, prior_answer=old,
                              source_type="model_prior", support=s_old,
                              alternatives=[{"claim": new, "support": round(s_new, 3), "source_type": kind_store,
                                             "status": "contested", "provenance": message[:200]}])
            return (f"That's a genuine conflict: {bd}. Neither side wins clearly, so I've stored it as contested with both "
                    f"sides kept instead of flipping."), {"decision": "contested", **info}
        self.store.log_rejection(q, new, kind, f"vote too close, no strong source: {bd}", s_new)
        return (f"I'm not convinced either way: {bd}. I'm keeping '{old}' for now and not storing your claim; a source would "
                f"settle it."), {"decision": "hold", **info}
