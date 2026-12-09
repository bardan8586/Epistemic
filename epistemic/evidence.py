"""Optional evidence lookup: check a disputed claim against Wikipedia (free, no key).

"What is truth for an AI?" A small model's memory is not enough, and the internet is messy.
So the agent treats evidence as weighted, not absolute: a retrieved encyclopedia passage counts
as a reputable reference (trust 0.75), the model reads it (reading comprehension is far easier
for a small model than recall), and the passage title + URL are stored as provenance.
Results are cached on disk so evaluations are reproducible and can be re-run offline.
"""
import html
import json
import os
import re
import urllib.parse

import requests

UA = {"User-Agent": "EpistemicModelPrototype/0.1 (local research prototype)"}
API = "https://en.wikipedia.org/w/api.php"


class Evidence:
    def __init__(self, cache_path="evidence_cache.json", max_passages=5, offline=False):
        self.cache_path = cache_path
        self.max_passages = max_passages
        self.offline = offline
        try:
            self.cache = json.load(open(cache_path))
        except Exception:
            self.cache = {}

    def _save(self):
        json.dump(self.cache, open(self.cache_path, "w"), indent=0)

    def _get(self, params):
        key = urllib.parse.urlencode(sorted(params.items()))
        if key in self.cache:
            return self.cache[key]
        if self.offline:
            return None
        try:
            r = requests.get(API, params={**params, "format": "json"}, headers=UA, timeout=15)
            r.raise_for_status()
            data = r.json()
        except Exception:
            return None
        self.cache[key] = data
        self._save()
        return data

    def search(self, query, limit=3):
        d = self._get({"action": "query", "list": "search", "srsearch": query, "srlimit": str(limit)})
        if not d:
            return []
        return [(h["title"], re.sub(r"<[^>]+>", "", html.unescape(h["snippet"]))) for h in d["query"]["search"]]

    def intro(self, title):
        d = self._get({"action": "query", "prop": "extracts", "explaintext": "1", "redirects": "1",
                       "titles": title})
        if not d:
            return ""
        pages = d["query"]["pages"]
        return next(iter(pages.values())).get("extract", "") or ""

    STOP = {"what", "which", "who", "whom", "when", "where", "why", "how", "does", "did", "do", "have", "has", "many", "much",
            "the", "is", "are", "was", "were", "of", "a", "an", "in", "on", "at", "to", "for", "by", "and", "or", "it", "its"}

    def _terms(self, text):
        return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in self.STOP]

    def _windows(self, text, q_terms, c_terms, k=2, width=700):
        """Top-k 3-sentence windows that mention a candidate and as many question terms as possible."""
        text = re.sub(r"\s+", " ", text)
        sents = re.split(r"(?<=[.!?])\s+", text)
        scored = []
        for i in range(len(sents)):
            win = " ".join(sents[i:i + 3])
            words = set(re.findall(r"[a-z0-9]+", win.lower()))
            qh, ch = len(q_terms & words), len(c_terms & words)
            scored.append((2 * qh + 2 * min(ch, 1) + 0.5 * ch + (1 if qh and ch else 0) - 0.002 * i, i, win))
        scored.sort(key=lambda x: -x[0])
        out, used = [], set()
        for sc, i, win in scored:
            if any(abs(i - j) < 3 for j in used):
                continue
            used.add(i); out.append(win[:width])
            if len(out) >= k:
                break
        return " ... ".join(out)

    def passages(self, question, candidates):
        q_terms = set(self._terms(question))
        kw = " ".join(self._terms(question))
        cands = []
        for c in candidates:
            short = " ".join(t for t in self._terms(c) if t not in q_terms) or c
            cands.append(short)
        c_terms = {t for c in cands for t in self._terms(c)}
        # keyword queries work far better than full questions on Wikipedia search
        plan = []
        for c in cands:
            plan.append([t for t, _ in self.search(c, limit=1)])
            plan.append([t for t, _ in self.search(f"{kw} {c}", limit=2)])
        plan.append([t for t, _ in self.search(kw, limit=2)])
        titles, seen = [], set()
        for depth in range(2):           # round-robin so every candidate gets a fair hearing
            for lst in plan:
                if depth < len(lst) and lst[depth] not in seen:
                    seen.add(lst[depth]); titles.append(lst[depth])
        out = []
        for title in titles:
            body = self.intro(title)
            if not body:
                continue
            out.append({"title": title, "text": self._windows(body, q_terms, c_terms),
                        "url": "https://en.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))})
            if len(out) >= self.max_passages:
                break
        return out
