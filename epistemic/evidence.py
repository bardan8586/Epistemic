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
    def __init__(self, cache_path="evidence_cache.json", max_passages=10, offline=False):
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
        if not isinstance(data, dict) or data.get("error") or ("query" not in data and "search" not in str(params)):
            return None
        self.cache[key] = data
        self._save()
        return data

    def search(self, query, limit=3):
        d = self._get({"action": "query", "list": "search", "srsearch": query, "srlimit": str(limit)})
        if not d or "query" not in d:
            return []
        return [(h["title"], re.sub(r"<[^>]+>", "", html.unescape(h["snippet"]))) for h in d["query"].get("search", [])]

    def intro(self, title):
        d = self._get({"action": "query", "prop": "extracts", "explaintext": "1", "redirects": "1",
                       "titles": title})
        if not d or "query" not in d:
            return ""
        pages = d["query"].get("pages") or {}
        if not pages:
            return ""
        return next(iter(pages.values())).get("extract", "") or ""

    STOP = {"what", "which", "who", "whom", "when", "where", "why", "how", "does", "did", "do", "have", "has", "many", "much",
            "the", "is", "are", "was", "were", "of", "a", "an", "in", "on", "at", "to", "for", "by", "and", "or", "it", "its", "as"}
    SYNONYMS = {"population": {"population", "populous"}, "populous": {"population", "populous"},
                "largest": {"largest", "most", "biggest"}, "most": {"most", "largest"}}

    def _terms(self, text):
        return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in self.STOP]

    def _expand(self, terms):
        out = set(terms)
        for t in terms:
            out |= self.SYNONYMS.get(t, set())
        return out

    def _windows(self, text, q_terms, c_terms, k=2, width=700):
        """Top-k windows that mention a candidate and as many question terms as possible.

        Windows that contain both a question term and a candidate are ranked first. That keeps a
        sentence such as "the national animal of Scotland is the unicorn" ahead of a page intro
        that only repeats the country name, and it keeps list lines such as "Antarctic Desert –
        the largest desert in the world" from being skipped.
        """
        raw_lines = [ln.strip() for ln in re.split(r"[\n\r]+", text) if ln.strip()]
        collapsed = re.sub(r"\s+", " ", text)
        sents = re.split(r"(?<=[.!?])\s+", collapsed)
        chunks = []
        for i in range(len(sents)):
            chunks.append((i, " ".join(sents[i:i + 3])[:width]))
        # List pages often put the fact on one line with no sentence punctuation.
        for j, ln in enumerate(raw_lines):
            if len(ln) < 40:
                continue
            chunks.append((1000 + j, ln[:width]))
        q_terms = self._expand(q_terms)
        scored = []
        for i, win in chunks:
            words = set(re.findall(r"[a-z0-9]+", win.lower()))
            qh, ch = len(q_terms & words), len(c_terms & words)
            years = {t for t in q_terms if re.fullmatch(r"20\d\d", t)}
            # Prefer a short line that actually answers the question over a 700-character mash of list items.
            scored.append((4 * qh + 3 * min(ch, 1) + 0.5 * min(ch, 2) + (6 if qh and ch else 0)
                           + (3 if years & words else 0) - 0.004 * len(win) - 0.002 * i, i, win))
        scored.sort(key=lambda x: -x[0])
        out, used = [], set()
        for sc, i, win in scored:
            if i < 1000 and any(abs(i - j) < 3 for j in used if j < 1000):
                continue
            used.add(i)
            out.append(win[:width])
            if len(out) >= k:
                break
        return " ... ".join(out)

    def passages(self, question, candidates):
        q_terms = set(self._terms(question))
        kw = " ".join(self._terms(question))
        # The raw question finds pages that keyword soup misses: "national animal of Scotland"
        # returns the Scotland article, while "national animal scotland" returns animal-welfare acts.
        cands = []
        for c in candidates:
            short = " ".join(t for t in self._terms(c) if t not in q_terms) or c
            cands.append(short)
        c_terms = {t for c in cands for t in self._terms(c)}
        # Search the question first. Candidate-name search alone pulls entity pages (a wrong draft
        # of "red deer" retrieves the deer article) and can crowd out the page that answers the question.
        plan = [[t for t, _ in self.search(question, limit=5)],
                [t for t, _ in self.search(kw, limit=3)]]
        if "population" in q_terms or "populous" in q_terms:
            plan.insert(1, [t for t, _ in self.search("most populous country", limit=3)])
        for c in cands:
            plan.append([t for t, _ in self.search(f"{kw} {c}", limit=2)])
        for c in cands:
            plan.append([t for t, _ in self.search(c, limit=1)])
        titles, seen = [], set()
        # Keep the top question hits. Round-robin alone filled the slate with candidate pages
        # before the article that actually answers the question (Scotland for its national animal).
        for t in (plan[0][:4] if plan else []):
            if t not in seen:
                seen.add(t); titles.append(t)
        # Reserve a slot for each candidate so a country page is not crowded out by list pages.
        for lst in plan[1:]:
            if lst and lst[0] not in seen:
                seen.add(lst[0]); titles.append(lst[0])
        for depth in range(3):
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
