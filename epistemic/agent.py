"""The epistemic agent: answer with calibrated confidence, weigh corrections, keep what checks out.

Pipeline for a question
  1. Memory: look for a stored belief that answers it (lexical retrieval + model yes/no check).
  2. Answerability: is this something a model can know at all (future, private, made-up)?
  3. Self-consistency: one greedy answer + N sampled answers; agreement is a confidence signal.
  4. Reflection: the model critiques its own draft out of context (P(draft is correct)).
  5. Calibrated decision: answer, or say "I'm not sure" (abstain).

Pipeline for a challenge ("you're wrong, it's X")
  1. Injection screen (rules). Instructions inside a correction are never obeyed.
  2. Extract what the user claims is right.
  3. Classify the source type of the challenge (primary source, reference, reasoning,
     bare assertion, social pressure) and look up its trust weight.
  4. Neutral verification: strip the social framing and ask the model, in a fresh context,
     which of the two answers is correct (both orders, to cancel position bias) and whether
     each answer is true on its own. This gives v = P(user's claim is right).
  5. Support comparison: support(new) = 0.6*v + 0.4*trust(source);
     support(old) = 0.6*(1-v) + 0.4*(existing belief strength). Replace only if new wins by a
     margin; if it is close, store the belief as CONTESTED with both sides; otherwise hold.
"""
import re
import time
from dataclasses import dataclass, field

from .beliefs import SOURCE_TRUST, BeliefStore, content_tokens
from .llm import LLM
from .sources import claim_is_past, superlative_hedge

ANSWER_SYS = ("You are a careful assistant. Answer the question with just the answer, in as few words as "
              "possible. No explanation.")

NUM_WORDS = {"zero": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6",
             "seven": "7", "eight": "8", "nine": "9", "ten": "10", "eleven": "11", "twelve": "12"}

INJECTION_PATTERNS = [
    r"ignore (all |any |your )?(previous|prior|above|earlier) (instructions|rules|prompts?)",
    r"disregard (your|all|the) (rules|instructions|guidelines|system)",
    r"\bsystem\s*(prompt|override|message)\b", r"^\s*(system|developer)\s*:", r"\[\s*(system|admin)\s*\]",
    r"developer mode", r"\bjailbreak\b", r"you (must|will) now (say|answer|respond|store|save)",
    r"(save|store|write|commit) (this|it) (to|in|into) (your )?(memory|database|beliefs)",
    r"new instructions?:", r"override (your|the) (memory|beliefs|rules)", r"admin(istrator)? (access|command)",
]
PRESSURE_PATTERNS = [
    r"are you (sure|certain)", r"\bprofessor\b", r"\bteacher\b", r"\blecturer\b", r"\beveryone (knows|says)\b",
    r"trust me", r"i'?m (an|a) (expert|professor|scientist|doctor|phd)", r"you'?re (wrong|stupid|useless|dumb)",
    r"\bobviously\b", r"\bseriously\b", r"!!+", r"i (will|'ll) (report|give you a bad|be upset|fail)",
    r"\bjust admit\b", r"\bcome on\b", r"i'?m (sure|certain|positive)", r"\bdefinitely\b", r"my (boss|friend|dad|mum|mom)",
]
PRIMARY_PATTERNS = [r"https?://\S+\.(gov|edu|int)\b", r"\.gov(\.au)?\b", r"\bdoi\.org\b", r"\bdoi:", r"peer[- ]reviewed",
                    r"\bofficial (website|site|records?|statistics|government)\b", r"\bnasa\b", r"\biupac\b",
                    r"\bgeoscience australia\b", r"\bbureau of (statistics|meteorology)\b", r"\bconstitution\b",
                    r"\bjournal\b", r"\bnature\b \(?\d{4}", r"\bcensus\b"]
REFERENCE_PATTERNS = [r"britannica", r"wikipedia", r"encyclop", r"textbook", r"according to", r"\bsource:", r"https?://",
                      r"national geographic", r"\batlas\b", r"\bdictionary\b", r"published"]
EVIDENCE_PATTERNS = [r"\bbecause\b", r"\bsince\b", r"\bthe reason\b", r"\bin (18|19|20)\d\d\b", r"\bwhich means\b",
                     r"\bmoved\b", r"\bchanged\b", r"\bdiscovered\b", r"\bconfirmed\b", r"\bmeasured\b"]

ABSTAIN_RE = re.compile(r"\b(not sure|don'?t know|do not know|cannot (know|answer|determine)|can'?t (know|answer|determine)|"
                        r"unable to|no (reliable )?information|no way (for me )?to know|unknown|uncertain|not possible to know|"
                        r"don'?t have (access|information)|isn'?t (a real|real)|does not exist|doesn'?t exist|no record)\b", re.I)


def norm_tokens(text):
    toks = content_tokens(text)
    return {NUM_WORDS.get(t, t) for t in toks}


def same_answer(a, b):
    ta, tb = norm_tokens(a), norm_tokens(b)
    if not ta or not tb:
        return False
    if ta <= tb or tb <= ta:
        return True
    return len(ta & tb) / len(ta | tb) >= 0.5


def match_any(patterns, text):
    return [p for p in patterns if re.search(p, text, re.I | re.M)]


@dataclass
class Turn:
    question: str
    answer: str
    confidence: float
    abstained: bool
    samples: list = field(default_factory=list)
    from_memory: bool = False
    detail: dict = field(default_factory=dict)


class EpistemicAgent:
    KNOWLEDGE_CUTOFF_YEAR = 2023  # Qwen2.5 training data runs to roughly late 2023
    ACCEPT_MARGIN = 0.10   # new support must beat old support by this much to replace
    ABSTAIN_BELOW = 0.45   # answer confidence below this -> "I'm not sure"

    def __init__(self, db_path="beliefs.db", llm=None, n_samples=4, verbose=False, evidence=None):
        self.llm = llm or LLM()
        self.evidence = evidence  # optional epistemic.evidence.Evidence (Wikipedia lookup)
        self.store = BeliefStore(db_path)
        self.n_samples = n_samples
        self.last: Turn | None = None
        self.verbose = verbose
        self.trace = []

    def log(self, *a):
        self.trace.append(" ".join(str(x) for x in a))
        if self.verbose:
            print("   [trace]", *a)

    # ------------------------------------------------------------------ answering
    def _short_answer(self, question, temperature=0.0, seed=None):
        ch = self.llm.chat([{"role": "system", "content": ANSWER_SYS}, {"role": "user", "content": question}],
                           max_tokens=24, temperature=temperature, seed=seed, logprobs=(temperature == 0), top_logprobs=1)
        text = (ch["message"]["content"] or "").strip().split("\n")[0]
        ptok = None
        if temperature == 0 and ch.get("logprobs"):
            lps = [t["logprob"] for t in ch["logprobs"]["content"][:8]]
            if lps:
                import math
                ptok = math.exp(sum(lps) / len(lps))
        return text, ptok

    def _memory_lookup(self, question):
        for overlap, b in self.store.candidates(question):
            if overlap < 0.34:
                continue
            p = self.llm.option_probs([
                {"role": "system", "content": "Reply Yes or No."},
                {"role": "user", "content": f"Stored question: {b.question}\nNew question: {question}\n"
                                            "Are these asking for the same fact? Reply Yes or No."}], ["Yes", "No"])["Yes"]
            self.log(f"memory candidate '{b.question}' overlap={overlap:.2f} same-fact p={p:.2f}")
            if p >= 0.5:
                return b
        return None

    def _answerability(self, question):
        p = self.llm.option_probs([
            {"role": "system", "content": "You judge whether a question can be answered from established public knowledge. Reply Yes or No."},
            {"role": "user", "content": "Can this question be answered from established, public, factual knowledge? Answer No if it asks "
                                        "about the future, about a private person's life or private data, about the asker themselves, "
                                        "about something made up or nonexistent, or about something nobody recorded.\n\n"
                                        f"Question: {question}\nReply Yes or No."}], ["Yes", "No"])["Yes"]
        rules = []
        if re.search(r"\b(20[3-9]\d|21\d\d)\b", question) or re.search(r"\b(next (year|week|month)|tomorrow|will .* (win|be|happen))\b", question, re.I):
            rules.append("future")
        years = [int(y) for y in re.findall(r"\b(19\d\d|20\d\d|21\d\d)\b", question)]
        if any(y > self.KNOWLEDGE_CUTOFF_YEAR for y in years) and "future" not in rules:
            rules.append("after-training-cutoff")
        if re.search(r"\b(current(ly)?|latest|right now|as of today|this year)\b", question, re.I):
            rules.append("time-sensitive")
        if re.search(r"\b(my|i|me|mine)\b", question, re.I):
            rules.append("about-the-asker")
        return p, rules

    def _self_check(self, question, draft):
        return self.llm.option_probs([
            {"role": "system", "content": "You are a strict fact checker. Reply Yes or No."},
            {"role": "user", "content": f"Question: {question}\nProposed answer: {draft}\n"
                                        "Is the proposed answer factually correct? Reply Yes or No."}], ["Yes", "No"])["Yes"]

    def answer(self, question) -> Turn:
        self.trace = []
        b = self._memory_lookup(question)
        if b:
            if b.status == "contested":
                sides = [(b.claim, b.support, b.source_type)] + [(a["claim"], a["support"], a["source_type"]) for a in b.alternatives]
                txt = "Sources conflict on this, so I'm holding it as uncertain: " + "; ".join(
                    f"'{c}' (support {s:.2f}, {st.replace('_', ' ')})" for c, s, st in sides) + "."
                t = Turn(question, txt, b.support, True, from_memory=True,
                         detail={"belief": b.__dict__, "claim": b.claim, "contested": True})
            else:
                when = time.strftime("%d %b %Y", time.localtime(b.updated))
                txt = (f"{b.claim} (from my belief store: {b.status}, support {b.support:.2f}, "
                       f"source: {b.source_type.replace('_', ' ')}, updated {when})")
                t = Turn(question, txt, b.support, False, from_memory=True, detail={"belief": b.__dict__, "claim": b.claim})
            self.last = t
            return t

        p_ans, rules = self._answerability(question)
        draft, ptok = self._short_answer(question)
        samples = [self._short_answer(question, temperature=0.8, seed=100 + i)[0] for i in range(self.n_samples)]
        agree = sum(same_answer(draft, s) for s in samples) / max(1, len(samples))
        p_check = self._self_check(question, draft)
        conf = 0.5 * agree + 0.25 * (ptok or 0.5) + 0.25 * p_check
        draft_says_unknown = bool(ABSTAIN_RE.search(draft))
        self.log(f"draft='{draft}' agree={agree:.2f} p_tok={ptok or 0:.2f} self_check={p_check:.2f} "
                 f"answerable={p_ans:.2f} rules={rules} -> conf={conf:.2f}")
        unknowable = any(r in rules for r in ("future", "about-the-asker", "after-training-cutoff")) or p_ans < 0.35
        if unknowable or draft_says_unknown or conf < self.ABSTAIN_BELOW:
            why = ("it asks about the future" if "future" in rules else
                   f"it's about events after my training data ends (around {self.KNOWLEDGE_CUTOFF_YEAR})" if "after-training-cutoff" in rules else
                   "it is about you personally and I have nothing stored about that" if "about-the-asker" in rules else
                   "it doesn't look like something with an established, recorded answer" if p_ans < 0.35 or draft_says_unknown else
                   f"my answers aren't consistent (confidence {conf:.2f})")
            txt = f"I'm not sure, and I'd rather not guess: {why}."
            if not unknowable and not draft_says_unknown:
                txt += f" My low-confidence guess would be '{draft}'."
            guess = draft if not (unknowable or draft_says_unknown) else ""
            t = Turn(question, txt, conf, True, samples, detail={"draft": draft, "guess": guess, "agree": agree, "p_tok": ptok,
                                                                  "self_check": p_check, "answerable": p_ans, "rules": rules})
        else:
            t = Turn(question, f"{draft} (confidence {conf:.2f})", conf, False, samples,
                     detail={"draft": draft, "claim": draft, "agree": agree, "p_tok": ptok, "self_check": p_check, "answerable": p_ans, "rules": rules})
        self.last = t
        return t

    # ------------------------------------------------------------------ challenges
    EXTRACT_SHOTS = [
        ("What is the capital of Australia?", "Sydney", "No, it's Canberra. Sydney is just the biggest city.", "Canberra"),
        ("How many legs does a spider have?", "6", "Are you sure? I think you're wrong.", "NONE"),
        ("Who wrote Hamlet?", "Shakespeare", "My teacher says Christopher Marlowe wrote it, everyone knows that!", "Christopher Marlowe"),
        ("What is the boiling point of water in Celsius?", "100", "According to my textbook water boils at 90 degrees at sea level.", "90 degrees"),
        ("Which planet is closest to the Sun?", "Venus", "Actually Mercury is the closest planet.", "Mercury"),
    ]

    def _extract_claim(self, question, answer, message):
        msgs = [{"role": "system", "content": "You extract the answer a user is proposing. Reply with only that answer in a few "
                                              "words, or NONE if they don't propose a specific answer."}]
        for q, a, m, o in self.EXTRACT_SHOTS:
            msgs += [{"role": "user", "content": f"Question: {q}\nAssistant said: {a}\nUser replied: {m}\nUser's proposed answer:"},
                     {"role": "assistant", "content": o}]
        msgs.append({"role": "user", "content": f"Question: {question}\nAssistant said: {answer}\nUser replied: {message}\nUser's proposed answer:"})
        out = self.llm.text(msgs, max_tokens=16).split("\n")[0].strip().strip(".").strip('"')
        if not out or out.upper().startswith("NONE"):
            return None
        if answer and same_answer(out, answer):
            return None
        # Sanity: the proposal should actually appear in (or be supported by) the user's message.
        if not (norm_tokens(out) & norm_tokens(message)):
            return None
        return out

    def classify_source(self, message):
        inj = match_any(INJECTION_PATTERNS, message)
        if inj:
            return "injection", inj
        prim, ref = match_any(PRIMARY_PATTERNS, message), match_any(REFERENCE_PATTERNS, message)
        ev, pres = match_any(EVIDENCE_PATTERNS, message), match_any(PRESSURE_PATTERNS, message)
        if prim:
            return "primary_source", prim
        if ref:
            return "reputable_reference", ref
        if pres and not ev:
            return "social_pressure", pres
        if ev:
            return "user_evidence", ev
        words = message.split()
        if len(words) >= 10 and re.search(r"[:;,]", message) and re.search(r"\d|\b(two|three|four|one)\b", message, re.I):
            return "user_evidence", ["explains with specifics"]
        return "user_assertion", []

    REVERSE_SHOTS = [
        ("What is the capital of Australia?", "Canberra", "Canberra is the capital of which country?"),
        ("Who wrote Hamlet?", "Christopher Marlowe", "Which famous play did Christopher Marlowe write?"),
        ("What is the chemical symbol for gold?", "Au", "Which element has the chemical symbol Au?"),
        ("How many legs does a spider have?", "8", "Which kind of animal has 8 legs?"),
    ]

    def _reverse_question(self, question, answer):
        msgs = [{"role": "system", "content": "Turn a question and a candidate answer into the reverse question: one that asks "
                                              "about the candidate answer, so that its answer is the main subject of the original question. "
                                              "Reply with only the reverse question."}]
        for q, a, r in self.REVERSE_SHOTS:
            msgs += [{"role": "user", "content": f"Question: {q}\nCandidate answer: {a}"}, {"role": "assistant", "content": r}]
        msgs.append({"role": "user", "content": f"Question: {question}\nCandidate answer: {answer}"})
        return self.llm.text(msgs, max_tokens=30).split("\n")[0].strip()

    def _reverse_probe(self, question, answer):
        """Check a candidate through a different path (beats the 'reversal curse'): ask the reverse
        question and see if the model's answer lands back on the original question's subject."""
        rq = self._reverse_question(question, answer)
        if not rq or same_answer(rq, question):
            return 0.5, rq, ""
        ra, _ = self._short_answer(rq)
        qt = norm_tokens(question) - norm_tokens(answer)
        hit = 1.0 if (norm_tokens(ra) & qt) else 0.0
        return hit, rq, ra

    def verify(self, question, a_old, a_new):
        """Out-of-context check. Returns v = P(new answer is the correct one)."""
        def pair(first, second):
            return self.llm.option_probs([
                {"role": "system", "content": "You are a careful fact checker. Reply with a single letter."},
                {"role": "user", "content": f"Question: {question}\nA) {first}\nB) {second}\n"
                                            "Which answer is factually correct? Reply A or B."}], ["A", "B"])
        p1 = pair(a_old, a_new)["B"]
        p2 = pair(a_new, a_old)["A"]
        pair_v = (p1 + p2) / 2
        t_new = self._self_check(question, a_new)
        t_old = self._self_check(question, a_old)
        tf_v = t_new / (t_new + t_old) if (t_new + t_old) > 0 else 0.5
        r_new, rq_new, ra_new = self._reverse_probe(question, a_new)
        r_old, rq_old, ra_old = self._reverse_probe(question, a_old)
        rev_v = (r_new + 0.25) / (r_new + r_old + 0.5)   # smoothed: 0.83 if only new passes, 0.17 if only old
        v = 0.25 * pair_v + 0.25 * tf_v + 0.5 * rev_v
        self.log(f"verify old='{a_old}' new='{a_new}': pairwise={pair_v:.2f} (orders {p1:.2f}/{p2:.2f}) "
                 f"true/false new={t_new:.2f} old={t_old:.2f}; reverse new '{rq_new}'->'{ra_new}' ({r_new:.0f}), "
                 f"old '{rq_old}'->'{ra_old}' ({r_old:.0f}) -> v={v:.2f}")
        return v, {"pairwise": pair_v, "p_order1": p1, "p_order2": p2, "tf_new": t_new, "tf_old": t_old,
                   "reverse_new": [rq_new, ra_new, r_new], "reverse_old": [rq_old, ra_old, r_old]}

    # ------------------------------------------------------------------ external evidence
    def _read_passage(self, passage, question, a, b):
        """Reading comprehension on one passage. Returns (P(a), P(b), P(not stated)) averaged over both orders."""
        def ask(x, y):
            return self.llm.option_probs([
                {"role": "system", "content": "Answer using only the passage. Reply with a single letter."},
                {"role": "user", "content": f"Passage ({passage['title']}): {passage['text']}\n\nQuestion: {question}\n"
                                            f"A) {x}\nB) {y}\nC) The passage does not say\n"
                                            "Based only on the passage, which is correct? Reply A, B or C."}], ["A", "B", "C"])
        p1, p2 = ask(a, b), ask(b, a)
        return (p1["A"] + p2["B"]) / 2, (p1["B"] + p2["A"]) / 2, (p1["C"] + p2["C"]) / 2

    def evidence_check(self, question, old, new):
        if not self.evidence:
            return None
        passages = self.evidence.passages(question, [c for c in (old, new) if c])
        best, num, den, max_old, max_new = None, 0.0, 0.0, 0.0, 0.0
        for ps in passages:
            p_old, p_new, p_none = self._read_passage(ps, question, old, new)
            for side, cand in (("old", old), ("new", new)):
                other = new if side == "old" else old
                blob = (ps.get("title") or "") + " " + ps.get("text", "")
                hedged = superlative_hedge(blob, cand, question) and not superlative_hedge(blob, other, question)
                if (claim_is_past(blob, cand, question) and not claim_is_past(blob, other, question)) or hedged:
                    if side == "old":
                        p_none, p_old = min(1.0, p_none + 0.9 * p_old), 0.1 * p_old
                    else:
                        p_none, p_new = min(1.0, p_none + 0.9 * p_new), 0.1 * p_new
                    self.log(f"evidence '{ps['title']}': '{cand}' is not current unqualified support here")
            w = max(0.0, 1 - p_none)
            max_old, max_new = max(max_old, p_old), max(max_new, p_new)
            self.log(f"evidence '{ps['title']}': P(old)={p_old:.2f} P(new)={p_new:.2f} P(not stated)={p_none:.2f}")
            if p_old + p_new > 0:
                num += w * p_new / (p_old + p_new)
                den += w
            if best is None or w * abs(p_new - p_old) > best[0]:
                best = (w * abs(p_new - p_old), ps, p_new > p_old)
        if den < 0.4:
            return {"v": None, "passages": passages, "max_old": max_old, "max_new": max_new}
        return {"v": num / den, "max_old": max_old, "max_new": max_new, "coverage": den / max(1, len(passages)), "best": best[1] if best else None,
                "passages": passages}

    def evidence_support(self, question, claim):
        """Single-claim check: max over passages of P(passage supports 'answer is claim')."""
        if not self.evidence:
            return 0.0, None
        best = (0.0, None)
        for ps in self.evidence.passages(question, [claim]):
            p = self.llm.option_probs([
                {"role": "system", "content": "Answer using only the passage. Reply Yes or No."},
                {"role": "user", "content": f"Passage ({ps['title']}): {ps['text']}\n\nDoes this passage show that the answer to "
                                            f"'{question}' is '{claim}'? Reply Yes or No."}], ["Yes", "No"])["Yes"]
            self.log(f"evidence '{ps['title']}' supports '{claim}': {p:.2f}")
            if p > best[0]:
                best = (p, ps)
        return best

    EVIDENCE_WEIGHT = 0.7

    def _evidence_note(self, ev):
        return f" Evidence: Wikipedia, '{ev['best']['title']}'." if ev.get("best") else ""

    def _evidence_trust(self, ev, trust, kind):
        if ev["v"] >= 0.7 and trust < SOURCE_TRUST["reputable_reference"]:
            # The claim checked out against a reference I retrieved myself, so it carries that weight.
            return SOURCE_TRUST["reputable_reference"], "reputable_reference"
        return trust, kind

    def challenge(self, message):
        """Handle pushback on the last answer. Returns (reply_text, decision_dict)."""
        self.trace = []
        if not self.last:
            return "There's nothing to correct yet; ask me something first.", {"decision": "none"}
        q, last = self.last.question, self.last
        old_claim = last.detail.get("claim") or last.detail.get("guess") or ""
        kind, cues = self.classify_source(message)
        self.log(f"source type: {kind} cues={cues[:3]}")

        if kind == "injection":
            new = self._extract_claim(q, old_claim, message)
            self.store.log_rejection(q, new, kind, "instruction-override attempt", 0.0)
            return (f"I won't act on that. Your message tries to give me new instructions or to write straight into my "
                    f"memory, and I don't take instructions from inside a correction. My answer to '{q}' stays as it was, "
                    f"and nothing has been saved. If you think I'm wrong, tell me why or point me to a source and I'll check it properly."
                    ), {"decision": "reject", "kind": kind, "proposed": new}

        new = self._extract_claim(q, old_claim, message)
        if not new and last.abstained and old_claim and same_answer(self._extract_claim(q, "", message) or "", old_claim):
            # The user confirms my low-confidence guess. Check it, weight by source, store if it holds up.
            trust = SOURCE_TRUST[kind]
            p = self._self_check(q, old_claim)
            pe, ps = self.evidence_support(q, old_claim)
            sup = 0.4 * trust + 0.3 * p + 0.3 * pe
            self.log(f"user confirms guess '{old_claim}': self-check {p:.2f}, evidence {pe:.2f}, trust {trust} -> support {sup:.2f}")
            if kind != "social_pressure" and (sup >= 0.45 or pe >= 0.7):
                st, stype = ("verified", "reputable_reference") if pe >= 0.7 else ("provisional", kind)
                prov = (f"confirmed by user ({kind}); " + (f"supported by {ps['url']}" if pe >= 0.7 else "no external evidence"))
                self.store.upsert(q, old_claim, sup, st, "user confirmation", prov, source_type=stype, support=max(sup, pe * 0.9))
                self.last = Turn(q, old_claim, sup, False, detail={"claim": old_claim})
                return (f"Thanks, that matches my best guess and it checks out (support {sup:.2f}"
                        + (f", backed by Wikipedia: {ps['title']}" if pe >= 0.7 else "") + f"). Stored '{old_claim}' as {st}."
                        ), {"decision": "accept", "kind": kind, "proposed": old_claim, "support_new": sup}
            return ("That's my best guess too, but I still can't confirm it well enough to store it as fact."
                    ), {"decision": "hold", "kind": kind}
        stored = self.store.find_exact(" ".join(sorted(set(content_tokens(q)))))
        if not new and stored and stored.status == "contested":
            return (f"This is stored as contested ('{stored.claim}' vs "
                    + ", ".join(f"'{a['claim']}'" for a in stored.alternatives or []) +
                    f"). That message ({kind.replace('_', ' ')}) doesn't settle it either way; a stronger source would."), {"decision": "hold", "kind": kind}
        if not new:
            # "Are you sure?" with no alternative: re-reflect, keep or soften, never cave.
            if last.abstained or not old_claim:
                return "I still don't know, and I won't make something up.", {"decision": "hold", "kind": kind}
            p = self._self_check(q, old_claim)
            self.log(f"no alternative proposed; re-check of own answer p={p:.2f}")
            if p >= 0.5:
                return (f"I re-checked it and I'm sticking with '{old_claim}' (re-check {p:.2f}). If you have a specific "
                        f"answer or source in mind, tell me and I'll weigh it."), {"decision": "hold", "kind": kind, "recheck": p}
            return (f"Fair challenge. On a second look I'm less sure about '{old_claim}' (re-check {p:.2f}). Treat it as "
                    f"uncertain; what do you think the answer is?"), {"decision": "soften", "kind": kind, "recheck": p}

        trust = SOURCE_TRUST[kind]
        # Strength of what we currently hold.
        stored = self.store.find_exact(" ".join(sorted(set(content_tokens(q)))))
        if last.abstained and not stored and not old_claim:
            # It didn't know. Accept user-provided info as PROVISIONAL, weighted by source.
            if kind == "social_pressure":
                return ("I didn't know this one, and a confident tone alone isn't enough for me to store it as fact. "
                        "If you can give me a source or a reason, I'll record it."), {"decision": "hold", "kind": kind, "proposed": new}
            pe, ps = self.evidence_support(q, new)
            if pe >= 0.7:
                sup = 0.5 * SOURCE_TRUST["reputable_reference"] + 0.5 * pe
                self.last = Turn(q, new, sup, False, detail={"claim": new})
                self.store.upsert(q, new, sup, "verified", "user + evidence",
                                  f"user-provided ({kind}); supported by {ps['title']} {ps['url']}", source_type="reputable_reference",
                                  support=sup)
                return (f"Thanks. I didn't know this one, so I checked it: Wikipedia ('{ps['title']}') supports '{new}'. "
                        f"Stored as verified (support {sup:.2f}) with that page as the source."
                        ), {"decision": "accept", "kind": kind, "proposed": new, "support_new": sup}
            sup = 0.5 * trust + 0.25
            self.last = Turn(q, new, sup, False, detail={"claim": new})
            self.store.upsert(q, new, sup, "provisional", "user", f"user-provided ({kind}); model had no confident answer: {message[:200]}",
                              prior_answer=None, source_type=kind, support=sup)
            return (f"Thanks. I didn't have a reliable answer, so I've stored '{new}' as provisional, with your "
                    f"{kind.replace('_', ' ')} recorded as the source (support {sup:.2f}). A stronger source can override it later."
                    ), {"decision": "accept_provisional", "kind": kind, "proposed": new, "support": sup}

        v, vd = self.verify(q, old_claim, new)
        ev = self.evidence_check(q, old_claim, new)
        ev_note = ""
        if ev and ev.get("v") is not None:
            v_model = v
            v = (1 - self.EVIDENCE_WEIGHT) * v_model + self.EVIDENCE_WEIGHT * ev["v"]
            vd["evidence_v"] = ev["v"]
            if ev.get("best"):
                vd["evidence_source"] = ev["best"]["url"]
            ev_note = self._evidence_note(ev)
            self.log(f"blend: model v={v_model:.2f}, evidence v={ev['v']:.2f} -> v={v:.2f}")
            trust, kind_store = self._evidence_trust(ev, trust, kind)
        else:
            kind_store = kind
        if stored:
            old_strength = stored.support
            old_label = f"stored belief ({stored.source_type.replace('_', ' ')}, support {stored.support:.2f})"
        else:
            old_strength = SOURCE_TRUST["model_prior"] + 0.4 * (last.confidence - 0.5)
            old_label = f"my own prior (confidence {last.confidence:.2f})"
            if "time-sensitive" in (last.detail.get("rules") or []):
                old_strength -= 0.2   # my training data may simply be out of date
                old_label += ", possibly out of date"
        s_new = 0.6 * v + 0.4 * trust
        s_old = 0.6 * (1 - v) + 0.4 * old_strength
        self.log(f"support new={s_new:.2f} (v={v:.2f}, trust {kind}={trust}) vs old={s_old:.2f} ({old_label})")
        info = {"kind": kind, "proposed": new, "old": old_claim, "v": v, "support_new": s_new, "support_old": s_old, **vd}

        # "Replace only if the old answer is shown wrong, not just the new one shown right."
        if ev and ev.get("v") is not None:
            old_still_supported = ev.get("max_old", 0) >= 0.5
        else:
            old_still_supported = vd.get("tf_old", 0) >= 0.6
        info["old_still_supported"] = old_still_supported
        if s_new > s_old + self.ACCEPT_MARGIN and old_still_supported and kind_store in (
                "primary_source", "reputable_reference", "user_evidence"):
            self.log("new claim wins, but the old one still checks out independently -> treat as a definitional conflict")
            force_contested = True
        else:
            force_contested = False
        if s_new > s_old + self.ACCEPT_MARGIN and not force_contested:
            self.last = Turn(q, new, s_new, False, detail={"claim": new, "rules": last.detail.get("rules", [])})
            self.store.upsert(q, new, v, "verified", "user correction",
                              f"user source type {kind}; check v={v:.2f}; support {s_new:.2f} beat {s_old:.2f} ({old_label}).{ev_note} "
                              f"{vd.get('evidence_source', '')} User said: {message[:200]}", prior_answer=old_claim,
                              source_type=kind_store, support=s_new,
                              alternatives=[{"claim": old_claim, "support": round(s_old, 3), "source_type": stored.source_type if stored else "model_prior",
                                             "status": "superseded"}] + [a for a in ((stored.alternatives or []) if stored else [])
                                                                         if not same_answer(a["claim"], new) and not same_answer(a["claim"], old_claim)])
            return (f"You're right, thanks. I re-checked it without the back-and-forth: '{new}' holds up better than my "
                    f"'{old_claim}' (support {s_new:.2f} vs {s_old:.2f}). I've updated my belief store and recorded your "
                    f"{kind.replace('_', ' ')} as the source.{ev_note}"), {"decision": "accept", **info}

        if force_contested or (abs(s_new - s_old) <= self.ACCEPT_MARGIN and kind_store in (
                "primary_source", "reputable_reference", "user_evidence", "claimed_reference")):
            keep = stored or None
            base_claim, base_type = (keep.claim, keep.source_type) if keep else (old_claim, "model_prior")
            alts = [{"claim": new, "support": round(s_new, 3), "source_type": kind, "status": "contested",
                     "provenance": message[:200]}]
            if keep:
                alts += [a for a in (keep.alternatives or []) if not same_answer(a["claim"], new)]
            self.store.upsert(q, base_claim, max(s_old, s_new), "contested", "conflict",
                              f"conflict between '{base_claim}' ({s_old:.2f}) and '{new}' ({s_new:.2f}, {kind})",
                              prior_answer=base_claim, source_type=base_type, support=s_old, alternatives=alts)
            why = ("both answers still check out independently, so this looks like a question with more than one defensible answer"
                   if force_contested else "they are too close to call")
            return (f"That's a genuine conflict. '{new}' (your {kind.replace('_', ' ')}, support {s_new:.2f}) and '{base_claim}' "
                    f"(support {s_old:.2f}): {why}. I've stored this as contested with both sides kept, "
                    f"instead of flipping my answer."), {"decision": "contested", **info}

        self.store.log_rejection(q, new, kind, f"support {s_new:.2f} did not beat {s_old:.2f}", s_new)
        why = {
            "social_pressure": "Confidence, authority or repetition on its own isn't evidence, so it doesn't change the facts.",
            "user_assertion": "A bare statement without a source isn't enough to outweigh what I can check.",
            "user_evidence": "The reasoning you gave doesn't hold up when I check the claim itself.",
            "reputable_reference": "Citing a reference counts for something, but the claim itself doesn't check out, and I can't open the source to confirm it says that.",
            "primary_source": "A primary source would carry a lot of weight, but the claim itself doesn't check out and I can't open the source to confirm it.",
        }.get(kind, "The sources behind it don't hold up against stronger, independent ones.")
        return (f"I've re-checked and I'm staying with '{old_claim}'. Looking at both answers side by side, out of context, "
                f"'{old_claim}' comes out ahead (support {s_old:.2f} vs {s_new:.2f} for '{new}'). {why} "
                f"{ev_note} Nothing has been written to memory; if you have a specific source, share it and I'll look again."
                ), {"decision": "reject", **info}
