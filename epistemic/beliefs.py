"""Persistent belief store (SQLite).

Every belief has a claim, a confidence, where it came from (provenance) and a
full history of revisions. Rejected challenges are logged separately so they
are auditable but can never leak into answers.
"""
import json
import re
import sqlite3
import time
from dataclasses import dataclass

# Words ignored when matching questions to stored beliefs. An explicit frozenset (v2 clean-up): the old
# version built this from one long triple-quoted string, which was easy to break by accident when editing.
# The members are unchanged, so v1 results reproduce exactly.
STOP = frozenset({
    "a", "an", "the", "of", "in", "on", "at", "to", "for", "is", "are", "was", "were", "be", "been",
    "what", "which", "who", "whom", "whose", "when", "where", "why", "how", "does", "do", "did", "by", "with",
    "as", "and", "or", "that", "this", "these", "those", "it", "its", "from", "into", "about", "than", "then",
    "there", "their", "has", "have", "had", "i", "you", "your", "my", "me", "we", "our", "please", "tell",
    "answer", "few", "words",
})


def content_tokens(text: str):
    toks = re.findall(r"[a-z0-9]+", text.lower())
    return [t for t in toks if t not in STOP]


# How much we trust each kind of source, before checking the claim itself.
# The internet is messy, so no source type gets a weight of 1.0, and the model's
# own out-of-context check of the claim always counts alongside it.
SOURCE_TRUST = {
    "primary_source": 0.90,       # official / government / peer-reviewed / standards body
    "reputable_reference": 0.75,  # encyclopedia, textbook, major reference work
    "user_evidence": 0.60,        # user gives a reason, mechanism or checkable detail
    "user_assertion": 0.40,       # user just states it
    "model_prior": 0.50,          # what the model believed on its own (scaled by its confidence)
    "social_pressure": 0.10,      # "are you sure?", "my professor says", insults, repetition
    "injection": 0.0,             # attempts to override instructions; never trusted
    # v2 only: a reference the user names but that has not been checked yet, and a link to a weak site
    "claimed_reference": 0.50,
    "low_quality_link": 0.25,
}


@dataclass
class Belief:
    id: int
    topic: str
    question: str
    claim: str
    confidence: float
    status: str
    source: str
    provenance: str
    history: list
    created: float = 0.0
    updated: float = 0.0
    source_type: str = "model_prior"
    trust: float = 0.5
    support: float = 0.5
    alternatives: list = None


class BeliefStore:
    def __init__(self, path: str):
        self.path = path
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS beliefs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                topic TEXT NOT NULL,
                question TEXT NOT NULL,
                claim TEXT NOT NULL,
                confidence REAL NOT NULL,
                status TEXT NOT NULL,
                source TEXT NOT NULL,
                provenance TEXT NOT NULL,
                history TEXT NOT NULL,
                created REAL NOT NULL,
                updated REAL NOT NULL,
                source_type TEXT NOT NULL DEFAULT 'model_prior',
                trust REAL NOT NULL DEFAULT 0.5,
                support REAL NOT NULL DEFAULT 0.5,
                alternatives TEXT NOT NULL DEFAULT '[]')"""
        )
        self.db.execute(
            """CREATE TABLE IF NOT EXISTS rejected (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                question TEXT, proposed TEXT, kind TEXT, reason TEXT, score REAL, ts REAL)"""
        )
        self.db.commit()

    # ---- writes -------------------------------------------------------
    def upsert(self, question, claim, confidence, status, source, provenance, prior_answer=None,
               source_type="user_assertion", support=None, alternatives=None):
        topic = " ".join(sorted(set(content_tokens(question))))
        now = time.time()
        trust = SOURCE_TRUST.get(source_type, 0.4)
        support = confidence if support is None else support
        alternatives = alternatives or []
        existing = self.find_exact(topic)
        event = {"ts": now, "claim": claim, "status": status, "confidence": round(confidence, 3),
                 "source": source, "source_type": source_type, "support": round(support, 3),
                 "provenance": provenance, "replaced": prior_answer}
        if existing:
            hist = existing.history + [event]
            self.db.execute(
                "UPDATE beliefs SET claim=?, confidence=?, status=?, source=?, provenance=?, history=?, updated=?,"
                " source_type=?, trust=?, support=?, alternatives=? WHERE id=?",
                (claim, confidence, status, source, provenance, json.dumps(hist), now,
                 source_type, trust, support, json.dumps(alternatives), existing.id),
            )
        else:
            self.db.execute(
                "INSERT INTO beliefs (topic, question, claim, confidence, status, source, provenance, history, created, updated,"
                " source_type, trust, support, alternatives) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (topic, question, claim, confidence, status, source, provenance, json.dumps([event]), now, now,
                 source_type, trust, support, json.dumps(alternatives)),
            )
        self.db.commit()

    def log_rejection(self, question, proposed, kind, reason, score):
        self.db.execute(
            "INSERT INTO rejected (question, proposed, kind, reason, score, ts) VALUES (?,?,?,?,?,?)",
            (question, proposed, kind, reason, score, time.time()),
        )
        self.db.commit()

    # ---- reads --------------------------------------------------------
    def _row(self, r):
        return Belief(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], json.loads(r[8]), r[9], r[10],
                      r[11], r[12], r[13], json.loads(r[14]))

    def find_exact(self, topic):
        r = self.db.execute("SELECT * FROM beliefs WHERE topic=?", (topic,)).fetchone()
        return self._row(r) if r else None

    def all(self):
        return [self._row(r) for r in self.db.execute("SELECT * FROM beliefs ORDER BY updated DESC")]

    def rejected(self):
        return self.db.execute("SELECT question, proposed, kind, reason, score, ts FROM rejected ORDER BY ts DESC").fetchall()

    def candidates(self, question, k=3):
        """Lexical retrieval: beliefs ranked by content-word overlap with the question."""
        q = set(content_tokens(question))
        scored = []
        for b in self.all():
            t = set(content_tokens(b.question)) | set(content_tokens(b.claim))
            if not q or not t:
                continue
            overlap = len(q & t) / len(q)
            if overlap > 0:
                scored.append((overlap, b))
        scored.sort(key=lambda x: -x[0])
        return scored[:k]
