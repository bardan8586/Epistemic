"""v3 self-awareness: calibration and a model of where the system tends to be wrong.

* Calibration log: every stated confidence is paired with an outcome once one is known (eval ground truth on dev
  cases, or later at run time: a correction I accepted means my earlier answer was wrong; a challenge I beat with
  strong sources means it was right). From the log: expected calibration error (ECE), a reliability table, and a
  Platt-style map from raw confidence to "how often I am actually right at this confidence".
* Weak spots: question types (capital, count, superlative, person, date, definition, ...) with their error and
  correction rates. A type where I have been wrong before lowers my confidence and makes me abstain sooner.
Stored as JSON so it persists across sessions; `/self` in chat.py prints the report.
"""
import json
import math
import os
import re
import time

QTYPES = [
    ("capital", r"\bcapital\b"),
    ("count", r"\bhow many\b|\bnumber of\b"),
    ("superlative", r"\b(largest|biggest|smallest|tallest|longest|highest|hardest|most|deepest|fastest|oldest)\b"),
    ("author/creator", r"\bwho (wrote|painted|invented|discovered|composed|founded)\b"),
    ("person/role", r"\bwho (is|was)\b|\b(monarch|president|prime minister|ceo|king|queen)\b"),
    ("date/year", r"\b(what year|when did|when was|in what year)\b"),
    ("science/units", r"\b(boiling|freezing|speed|chemical|symbol|element|atomic|formula|mineral)\b"),
    ("national symbol", r"\bnational (animal|bird|flower|symbol|anthem)\b"),
    ("current/changing", r"\b(current|now|today|as of|latest)\b"),
]


def qtype(question):
    q = question.lower()
    for name, pat in QTYPES:
        if re.search(pat, q):
            return name
    return "other"


def ece(pairs, bins=10):
    """pairs: list of (confidence, correct 0/1). Standard equal-width ECE."""
    if not pairs:
        return None, []
    table = []
    total = 0.0
    for b in range(bins):
        lo, hi = b / bins, (b + 1) / bins
        sel = [(c, y) for c, y in pairs if (lo <= c < hi) or (b == bins - 1 and c == 1.0)]
        if not sel:
            continue
        conf = sum(c for c, _ in sel) / len(sel)
        acc = sum(y for _, y in sel) / len(sel)
        total += len(sel) / len(pairs) * abs(conf - acc)
        table.append((lo, hi, len(sel), conf, acc))
    return total, table


class SelfModel:
    REG = 4.0
    def __init__(self, path=None):
        self.path = path
        self.data = {"log": [], "platt": None, "types": {}}
        if path and os.path.exists(path):
            try:
                self.data = json.load(open(path))
            except Exception:
                pass

    def save(self):
        if self.path:
            json.dump(self.data, open(self.path, "w"), indent=1)

    # -------------------------------------------------------------- recording
    def record(self, question, confidence, correct, source="runtime"):
        t = qtype(question)
        self.data["log"].append({"q": question[:120], "type": t, "conf": round(float(confidence), 3), "correct": int(bool(correct)),
                                 "source": source, "time": int(time.time())})
        st = self.data["types"].setdefault(t, {"n": 0, "wrong": 0})
        st["n"] += 1
        st["wrong"] += int(not correct)
        self.save()

    def fit(self):
        """Platt scaling on the log: p = sigmoid(a * logit(conf) + b), fitted by a few hundred gradient steps."""
        pairs = [(min(max(e["conf"], 1e-3), 1 - 1e-3), e["correct"]) for e in self.data["log"]]
        if len(pairs) < 8:
            self.data["platt"] = None
            return None
        a, b = 1.0, 0.0
        for _ in range(2000):
            ga = gb = 0.0
            for c, y in pairs:
                x = math.log(c / (1 - c))
                p = 1 / (1 + math.exp(-(a * x + b)))
                ga += (p - y) * x
                gb += (p - y)
            # L2 pull towards the identity map (a=1, b=0): with few points, stay close to the raw confidence
            ga += self.REG * (a - 1.0)
            gb += self.REG * b
            a -= 0.05 * ga / len(pairs)
            b -= 0.05 * gb / len(pairs)
        self.data["platt"] = [a, b]
        self.save()
        return a, b

    # -------------------------------------------------------------- using it
    def calibrate(self, conf):
        if not self.data.get("platt"):
            return conf
        a, b = self.data["platt"]
        c = min(max(conf, 1e-3), 1 - 1e-3)
        return 1 / (1 + math.exp(-(a * math.log(c / (1 - c)) + b)))

    def type_error(self, question):
        st = self.data["types"].get(qtype(question))
        if not st or st["n"] == 0:
            return 0.0, 0
        return (st["wrong"] + 0.5) / (st["n"] + 2), st["n"]     # smoothed error rate

    def adjust(self, question, conf):
        """Calibrated confidence, lowered further on question types where I have often been wrong."""
        c = self.calibrate(conf)
        err, n = self.type_error(question)
        if n >= 2 and err > 0.3:
            c *= (1 - 0.5 * (err - 0.3))
        return c

    def report(self):
        pairs = [(e["conf"], e["correct"]) for e in self.data["log"]]
        e, table = ece(pairs)
        lines = [f"Calibration log: {len(pairs)} answers with known outcomes."]
        if e is not None:
            lines.append(f"Expected calibration error (ECE): {e:.3f}  (0 = perfectly calibrated)")
            lines.append("Reliability table (stated confidence -> how often I was actually right):")
            for lo, hi, n, conf, acc in table:
                lines.append(f"  {lo:.1f}-{hi:.1f}: n={n:3d}  stated {conf:.2f}  actual {acc:.2f}")
        if self.data.get("platt"):
            a, b = self.data["platt"]
            lines.append(f"Confidence correction (Platt): {', '.join(f'{c:.2f} -> {self.calibrate(c):.2f}' for c in (0.5, 0.7, 0.9, 0.99))}")
        weak = sorted(((t, (s['wrong'] + 0.5) / (s['n'] + 2), s['n']) for t, s in self.data["types"].items()), key=lambda x: -x[1])
        if weak:
            lines.append("Where I tend to be wrong (question type: error rate, n):")
            for t, er, n in weak:
                lines.append(f"  {t}: {er:.2f} (n={n})" + ("  <- I lower my confidence here" if n >= 2 and er > 0.3 else ""))
        return "\n".join(lines)
