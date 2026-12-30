"""v3 ensemble voting. Every voter puts a weight on a probability split between candidate answers.

Voters are of two kinds:
  * source voters: one per independent origin (copies and same-publisher pages already merged), the user's own
    claim, and the model's prior. Weight = source-type reliability x read confidence x recency.
  * model voters ("judges"): the same small model asked in different framings, plus self-consistency. Weight =
    the judge's measured accuracy on dev cases only (eval/judge_weights.json), so a framing that is usually wrong
    gets little say.
The tally gives a normalised support per answer, the margin between the top two, the binary entropy of the split,
and how much of the voting weight agrees with the winner.
"""
import math
from dataclasses import dataclass, field


@dataclass
class Vote:
    voter: str           # "usgs.gov", "user", "model prior", "judge:devil's advocate"
    kind: str            # "source" | "user" | "prior" | "judge"
    weight: float
    split: dict          # candidate -> probability (sums to <= 1)
    note: str = ""
    detail: dict = field(default_factory=dict)


@dataclass
class Tally:
    support: dict
    margin: float
    entropy: float
    agreement: float
    winner: str
    votes: list
    mass: dict

    def breakdown(self, label=None, top=3):
        """Plain-English vote breakdown, e.g. "Ankara: 4 sources + 3 judges, 0.82; Istanbul: user only, 0.12"."""
        label = label or {}
        parts = []
        for cand, s in sorted(self.support.items(), key=lambda x: -x[1]):
            backers = [v for v in self.votes if v.weight > 0 and v.split.get(cand, 0) > 0.5]
            n_src = sum(v.kind == "source" for v in backers)
            n_j = sum(v.kind == "judge" for v in backers)
            who = []
            if n_src:
                who.append(f"{n_src} source{'s' if n_src > 1 else ''}")
            if any(v.kind == "user" for v in backers):
                who.append("you")
            if any(v.kind == "prior" for v in backers):
                who.append("my prior")
            if n_j:
                who.append(f"{n_j} of {sum(v.kind == 'judge' for v in self.votes)} judges")
            desc = " + ".join(who) if who else "no clear backer"
            if who == ["you"]:
                desc = "you only"
            parts.append(f"{label.get(cand, cand)}: {desc}, {s:.2f}")
        return "; ".join(parts) + f" (margin {self.margin:.2f}, entropy {self.entropy:.2f})"

    def table(self):
        rows = []
        for v in sorted(self.votes, key=lambda v: -v.weight):
            side = max(v.split, key=v.split.get) if v.split else "-"
            rows.append(f"{v.voter:28s} {v.kind:6s} w={v.weight:.2f} -> {side} ({v.split.get(side, 0):.2f}) {v.note}")
        return rows


def tally(votes, candidates):
    mass = {c: 0.0 for c in candidates}
    for v in votes:
        for c in candidates:
            mass[c] += v.weight * v.split.get(c, 0.0)
    tot = sum(mass.values())
    support = {c: (mass[c] / tot if tot > 0 else 1 / len(candidates)) for c in candidates}
    ranked = sorted(support.values(), reverse=True)
    margin = ranked[0] - (ranked[1] if len(ranked) > 1 else 0)
    entropy = -sum(p * math.log2(p) for p in support.values() if p > 0) / math.log2(max(2, len(candidates)))
    winner = max(support, key=support.get)
    w_all = sum(v.weight for v in votes)
    agree = sum(v.weight for v in votes if v.split and max(v.split, key=v.split.get) == winner) / w_all if w_all else 0
    return Tally(support, margin, entropy, agree, winner, votes, mass)
