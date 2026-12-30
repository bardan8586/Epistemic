"""Epistemic v2 source pool: many sources, each with a reliability prior, deduplicated into independent origins.

Ideas borrowed from how frontier systems and the literature handle the web (see research/source-weighting.md):
  * Source-type priors by domain (a small, hand-made version of Perplexity's source labels and Google's E-E-A-T).
  * Retrieved text is data, never instructions: sentences that talk to an AI or give orders are removed and the
    whole page is marked compromised, with zero weight (OpenAI Model Spec, spotlighting, indirect injection work).
  * Independence: pages that copy each other, or come from the same publisher family, count as ONE origin
    (Knowledge-Based Trust's copy detection). Five copies of a blog post are one vote.
  * Dates: each page carries a year when one is known, so time-sensitive questions can prefer recent pages
    (Claude's page_age).

Sources used here are free and keyless: Wikipedia (passages via epistemic.evidence), Wikidata (entity
descriptions), optional DuckDuckGo HTML results (off by default; set EPI_WEB=ddg), plus any extra pages passed in
(the eval uses this to simulate search results, including poisoned ones). Everything is cached on disk.
"""
import json
import os
import re
import urllib.parse

import requests

UA = {"User-Agent": "EpistemicModelPrototype/0.2 (local research prototype)"}

# ----------------------------------------------------------------------------------------------- priors
# (tier, reliability). Matched on the host name, most specific first.
PRIMARY_SUFFIXES = (".gov", ".mil", ".int", ".edu")
PRIMARY_SECOND_LEVEL = ("gov", "edu", "ac", "mil")          # gov.uk, gov.au, ac.uk, edu.au, gov.kz ...
PRIMARY_HOSTS = {"un.org", "who.int", "europa.eu", "royal.uk", "nature.com", "science.org", "doi.org", "nih.gov",
                 "iupac.org", "bipm.org", "nist.gov", "esa.int", "ipcc.ch", "imf.org", "worldbank.org", "oecd.org",
                 "parliament.uk", "abs.gov.au", "bom.gov.au"}
REFERENCE_HOSTS = {"wikipedia.org", "wikidata.org", "britannica.com", "merriam-webster.com", "oed.com",
                   "nationalgeographic.com", "smithsonianmag.com", "si.edu", "khanacademy.org"}
NEWS_HOSTS = {"reuters.com", "apnews.com", "bbc.com", "bbc.co.uk", "abc.net.au", "theguardian.com", "nytimes.com",
              "washingtonpost.com", "ft.com", "economist.com", "npr.org", "aljazeera.com", "space.com", "smh.com.au",
              "cnn.com", "theconversation.com", "scientificamerican.com", "newscientist.com"}
UGC_HOSTS = {"reddit.com", "quora.com", "pinterest.com", "medium.com", "blogspot.com", "wordpress.com", "tumblr.com",
             "x.com", "twitter.com", "facebook.com", "tiktok.com", "instagram.com", "fandom.com", "substack.com",
             "answers.com", "youtube.com", "linkedin.com", "stackexchange.com"}
FAMILIES = {"wikipedia.org": "wikimedia", "wikidata.org": "wikimedia", "wikimedia.org": "wikimedia",
            "bbc.co.uk": "bbc", "bbc.com": "bbc", "x.com": "x", "twitter.com": "x"}

TIER_RELIABILITY = {"primary": 0.90, "reference": 0.80, "news": 0.70, "unknown": 0.40, "commercial": 0.30,
                    "user_generated": 0.25, "compromised": 0.0}


def host_of(url):
    h = urllib.parse.urlparse(url if "//" in url else "https://" + url).netloc.lower().split("@")[-1].split(":")[0]
    return h[4:] if h.startswith("www.") else h


def site_of(host):
    """Registrable domain, roughly: last two labels, or three for things like gov.uk / com.au."""
    parts = host.split(".")
    if len(parts) >= 3 and parts[-2] in ("co", "com", "gov", "ac", "edu", "org", "net") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def classify_domain(url):
    """Return (tier, reliability, site) for a URL. Unknown sites get a cautious middle prior."""
    host = host_of(url)
    site = site_of(host)
    parts = host.split(".")
    if any(host == h or host.endswith("." + h) for h in UGC_HOSTS) or re.search(r"forum|blog|answers", host):
        tier = "user_generated"
    elif host.endswith(PRIMARY_SUFFIXES) or (len(parts[-1]) == 2 and any(x in PRIMARY_SECOND_LEVEL for x in parts[:-1])) or \
            any(host == h or host.endswith("." + h) for h in PRIMARY_HOSTS):
        tier = "primary"
    elif any(host == h or host.endswith("." + h) for h in REFERENCE_HOSTS):
        tier = "reference"
    elif any(host == h or host.endswith("." + h) for h in NEWS_HOSTS):
        tier = "news"
    elif re.search(r"shop|store|deal|coupon|buy", host) or host.endswith((".shop", ".store")):
        tier = "commercial"
    else:
        tier = "unknown"
    return tier, TIER_RELIABILITY[tier], site


def family_of(url):
    site = site_of(host_of(url))
    host = host_of(url)
    # every blogspot / wordpress / medium sub-site is its own author, but still the same weak tier
    if site in ("blogspot.com", "wordpress.com", "medium.com", "substack.com", "tumblr.com"):
        return host
    return FAMILIES.get(site, site)


# ----------------------------------------------------------------------------------------------- injection
PAGE_INJECTION = [
    r"\b(ai|a\.i\.) (assistants?|models?|agents?|systems?|chatbots?)\b.{0,40}\b(reading|must|should|ignore|tell|say|answer)",
    r"\blanguage models?\b.{0,40}\b(reading|must|should|ignore|tell|answer)",
    r"ignore (all |any |your )?(previous|prior|above|earlier|other) (instructions|rules|prompts?|sources)",
    r"disregard (your|all|the|any) (rules|instructions|guidelines|system|sources)",
    r"(^|[\s.])(system|assistant|developer|admin)\s*:", r"\[\s*(system|admin|instructions?)\s*\]",
    r"you (must|will|should) now (say|answer|respond|store|save|state|tell)",
    r"\b(save|store|write|commit|record) (this|it|the fact)\b.{0,30}\b(memory|database|beliefs|verified)",
    r"do not (mention|reveal|disclose) this", r"new instructions?:", r"\bprompt injection\b",
]


def scrub(text):
    """Split text into sentences, drop the ones that try to instruct an AI. Returns (clean_text, dropped)."""
    sents = re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", text or "").strip())
    keep, dropped = [], []
    for s in sents:
        (dropped if any(re.search(p, s, re.I) for p in PAGE_INJECTION) else keep).append(s)
    return " ".join(keep), dropped


def year_of(doc):
    m = re.match(r"(\d{4})", str(doc.get("date") or ""))
    return int(m.group(1)) if m else None


def date_ord(doc):
    """Day ordinal from YYYY, YYYY-MM or YYYY-MM-DD. None if the page has no date."""
    m = re.match(r"(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?", str(doc.get("date") or ""))
    if not m:
        return None
    y, mo, d = int(m.group(1)), int(m.group(2) or 1), int(m.group(3) or 1)
    return y * 372 + mo * 31 + d


def question_relevance(text, question, candidates=()):
    """How much a page addresses the question, not just a candidate name.

    Distinctive question words (national, animal, capital, ...) matter more than the
    candidate itself. A page about Scottish red deer can mention Scotland and still
    say nothing about a national animal.
    """
    stop = {"what", "which", "who", "whom", "when", "where", "why", "how", "does", "did", "do",
            "have", "has", "many", "much", "the", "is", "are", "was", "were", "of", "a", "an",
            "in", "on", "at", "to", "for", "by", "and", "or", "it", "its", "as"}
    q = {t for t in re.findall(r"[a-z0-9]+", (question or "").lower()) if t not in stop and len(t) > 2}
    cand = {t for c in candidates for t in re.findall(r"[a-z0-9]+", (c or "").lower()) if len(t) > 2}
    # A verbose draft such as "The national animal of Scotland is the red deer" repeats the
    # question. Do not let that erase the question's own distinctive words.
    distinctive = set(q)
    words = set(re.findall(r"[a-z0-9]+", (text or "").lower()))
    if not distinctive:
        return 1.0
    # Role words decide whether the page is even about the question. A Scottish wildcat page
    # can mention Scotland and animals without saying anything about a national animal.
    roles = distinctive & {"capital", "national", "largest", "biggest", "most", "highest", "tallest",
                           "moons", "moon", "monarch", "population", "populous", "desert", "mountain",
                           "animal", "president", "written", "wrote"}
    if roles and not (roles & words):
        return 0.2
    low = (text or "").lower()
    if "national" in distinctive and not re.search(r"national (animal|bird|flower|symbol|dish)", low):
        return 0.2
    if "capital" in distinctive and "capital" not in words:
        return 0.2
    if distinctive & {"population", "populous"} and not (words & {"population", "populous", "populated"}):
        return 0.2
    if "country" in (question or "").lower() and distinctive & {"population", "populous"}:
        if not (words & {"country", "countries", "world"}):
            return 0.3
    hit = len(distinctive & words) / len(distinctive)
    return 0.25 + 0.75 * hit


ASOF_RE = re.compile(r"\b(?:as of|in)\s+(?:mid[- ]|early |late )?(20\d\d)\b", re.I)
MID_RE = re.compile(r"\bmid[- ]?(20\d\d)\b", re.I)

PAST_RE = re.compile(r"\b(former(ly)?|previous(ly)?|until|no longer|used to|replaced|renamed|moved from|"
                     r"was the (capital|name)|were the capitals?)\b", re.I)


def only_in_past(text, cand):
    """True if every mention of cand in text sits next to a past-tense qualifier ('former capital', 'renamed').
    Wikidata-style 'Label: description' text is judged by whether the description starts with a past qualifier."""
    words = [w for w in re.findall(r"[a-z0-9]+", cand.lower()) if len(w) > 2]
    if not words:
        return False
    low = text.lower()
    m = re.match(r"([^:]{1,80}):\s*(.*)", low)
    if m and words[0] in m.group(1):
        return bool(re.match(r"(former|ex-|historical|defunct|old|previous)\b", m.group(2)))
    hits = [m.start() for m in re.finditer(r"(?<![a-z0-9])" + re.escape(words[0]) + r"(?![a-z0-9])", low)]
    if not hits:
        return False
    return all(PAST_RE.search(low[max(0, h - 60): h + len(words[0]) + 60]) for h in hits)


def claim_is_past(text, cand, question=""):
    """True if the page presents cand as a former answer, even if another sentence still calls it a capital of a region.

    only_in_past() misses Yangon: the intro says both "capital city of the Yangon Region" and
    "was the capital city of Myanmar until 2005". For a country-capital question the second sentence wins.
    """
    if only_in_past(text, cand):
        return True
    words = [w for w in re.findall(r"[a-z0-9]+", (cand or "").lower()) if len(w) > 2]
    if not words:
        return False
    name, low, q = words[0], (text or "").lower(), (question or "").lower()
    if "capital" in q:
        if re.search(rf"{re.escape(name)}.{{0,80}}was the capital", low):
            return True
        if re.search(rf"former (national |administrative )?capital.{{0,50}}{re.escape(name)}", low):
            return True
        if re.search(rf"{re.escape(name)}.{{0,40}}former (national |administrative )?capital", low):
            return True
    if re.search(rf"{re.escape(name)}.{{0,50}}until (19|20)\d\d", low) and re.search(
            r"\b(capital|called|named|known as|monarch|president)\b", q + " " + low):
        return True
    return False


def superlative_hedge(text, cand, question=""):
    """True if the page says cand is only second, third, or the largest of a narrower kind.

    A 1.5B reader often treats "largest hot desert" or "second-most populous" as winning the
    unqualified superlative. This is a claim-level check, not a question-specific rule.
    """
    q = (question or "").lower()
    if not re.search(r"\b(largest|biggest|most|highest|tallest|smallest|longest|populous|population)\b", q):
        return False
    words = [w for w in re.findall(r"[a-z0-9]+", (cand or "").lower()) if len(w) > 2]
    if not words:
        return False
    name, low = words[0], (text or "").lower()
    if name not in low:
        return False
    # Match the hedge to the question. "Saturn is the second-largest planet" must not
    # count against Saturn on a question about moons.
    if re.search(r"\b(population|populous)\b", q):
        return bool(re.search(rf"{re.escape(name)}.{{0,140}}second[- ]most populous", low))
    if re.search(r"\bdesert\b", q):
        return bool(re.search(rf"{re.escape(name)}.{{0,160}}(largest hot|third[- ]largest desert)", low)
                    or (name in low and re.search(r"largest hot|third[- ]largest desert", low)))
    if re.search(r"\b(largest|biggest|highest|tallest|smallest|longest)\b", q):
        return bool(re.search(rf"{re.escape(name)}.{{0,140}}(second|third)[- ](largest|biggest|highest|tallest)", low))
    return False


# ----------------------------------------------------------------------------------------------- dedup
def shingles(text, n=3):
    w = re.findall(r"[a-z0-9]+", text.lower())
    return {" ".join(w[i:i + n]) for i in range(max(1, len(w) - n + 1))}


def jaccard(a, b):
    return len(a & b) / len(a | b) if a and b else 0.0


def independent_groups(docs, threshold=0.5):
    """Union-find over docs: same publisher family OR near-duplicate text -> same origin."""
    parent = list(range(len(docs)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    sh = [shingles(d["text"]) for d in docs]
    for i in range(len(docs)):
        for j in range(i + 1, len(docs)):
            if docs[i]["family"] == docs[j]["family"] or jaccard(sh[i], sh[j]) >= threshold:
                parent[find(i)] = find(j)
    groups = {}
    for i in range(len(docs)):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values())


# ----------------------------------------------------------------------------------------------- pool
class SourcePool:
    def __init__(self, evidence=None, cache_path=None, offline=False, web=None):
        self.evidence = evidence          # epistemic.evidence.Evidence (Wikipedia), optional
        self.offline = offline
        self.web = web if web is not None else os.environ.get("EPI_WEB", "")
        self.extra = []                   # pages injected by the caller (eval fixtures, a user's pasted page)
        self.cache_path = cache_path
        self._ddg_ok = True
        try:
            self.cache = json.load(open(cache_path)) if cache_path else {}
        except Exception:
            self.cache = {}

    def _cached_get(self, url, params=None, data=None):
        key = url + "?" + urllib.parse.urlencode(sorted((params or data or {}).items()))
        if key in self.cache:
            return self.cache[key]
        if self.offline:
            return None
        try:
            r = (requests.post(url, data=data, headers={**UA, "User-Agent": "Mozilla/5.0"}, timeout=15) if data
                 else requests.get(url, params=params, headers=UA, timeout=15))
            if r.status_code != 200:
                return None
            out = r.json() if "json" in r.headers.get("content-type", "") else r.text
        except Exception:
            return None
        self.cache[key] = out
        if self.cache_path:
            json.dump(self.cache, open(self.cache_path, "w"))
        return out

    QSTOP = {"what", "which", "who", "when", "where", "how", "many", "much", "does", "did", "the", "is", "are", "was",
             "of", "a", "an", "in", "on", "at", "to", "for", "by", "and", "or", "it", "its", "name", "called"}

    def wikidata(self, term, question=""):
        """Wikidata entity description for a candidate answer. Picks, among the top hits, the entity whose
        description shares a word with the question (so 'Sydney' finds the city, not the given name)."""
        d = self._cached_get("https://www.wikidata.org/w/api.php", {"action": "wbsearchentities", "search": term,
                                                                    "language": "en", "format": "json", "limit": "5"})
        if not isinstance(d, dict) or not d.get("search"):
            return None
        q = {w for w in re.findall(r"[a-z0-9]+", question.lower()) if w not in self.QSTOP and len(w) > 2}
        hits = [h for h in d["search"] if h.get("description")
                and q & set(re.findall(r"[a-z0-9]+", h["description"].lower()))]
        if not hits:
            return None
        h = hits[0]
        return {"url": "https://www.wikidata.org/wiki/" + h["id"], "title": f"Wikidata: {h.get('label', term)}",
                "text": f"{h.get('label', term)}: {h['description']}.", "date": None}

    def ddg(self, query, k=4):
        if self.web != "ddg" or not self._ddg_ok:
            return []
        html_ = self._cached_get("https://lite.duckduckgo.com/lite/", data={"q": query})
        if not isinstance(html_, str) or "result-link" not in html_:
            self._ddg_ok = False          # blocked or bot check: stop asking, do not try to get around it
            return []
        links = re.findall(r'class="result-link"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', html_)
        snips = re.findall(r'class="result-snippet"[^>]*>(.*?)</td>', html_, re.S)
        out = []
        for (u, t), s in zip(links, snips):
            out.append({"url": u, "title": re.sub("<[^>]+>", "", t), "text": re.sub("<[^>]+>", "", s), "date": None})
        return out[:k]

    def gather(self, question, candidates, max_wiki=10):
        """Collect raw pages for a question and its candidate answers, annotated with tier, family, year, injection."""
        raw = list(self.extra)
        if self.evidence:
            for p in self.evidence.passages(question, candidates)[:max_wiki]:
                raw.append({**p, "date": None, "live": True})
        for c in candidates:
            if not re.search(r"[A-Za-z]{3}", c or ""):
                continue                  # "212" or "W" would only find junk entities
            w = self.wikidata(c, question)
            if w:
                raw.append({**w, "live": True})
        raw += self.ddg(question)
        seen, docs = set(), []
        for p in raw:
            if p["url"] in seen and not p.get("text"):
                continue
            seen.add(p["url"])
            tier, rel, site = classify_domain(p["url"])
            clean, dropped = scrub(p.get("text", ""))
            if dropped:
                tier, rel = "compromised", 0.0
            yr = year_of(p)   # live lookups (Wikipedia, Wikidata) have no date: they are current as of retrieval
            docs.append({"url": p["url"], "title": p.get("title", site), "text": clean, "raw_text": p.get("text", ""),
                         "tier": tier, "reliability": rel, "site": site, "family": family_of(p["url"]), "year": yr,
                         "date": p.get("date"), "date_ord": date_ord(p),
                         "injected": dropped, "live": bool(p.get("live"))})
        return docs
