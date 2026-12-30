"""Local demo UI for the epistemic model. CPU only, no paid APIs.

  python web.py                 # v2 source-weighted agent, Wikipedia evidence on
  python web.py --v1            # original v1 agent
  python web.py --v3            # voting + self-model
  python web.py --offline       # no Wikipedia lookup
  python web.py --port 7860

Then open http://127.0.0.1:7860
The page shows the belief store, rejected claims, retrieved sources, and why a
challenge was accepted, rejected, marked contested, or held.
"""
import argparse
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from epistemic.agent import EpistemicAgent
from epistemic.agent_v2 import EpistemicAgentV2
from epistemic.agent_v3 import EpistemicAgentV3
from epistemic.evidence import Evidence
from epistemic.sources import SourcePool

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = os.path.join(HERE, "web", "index.html")


def make_agent(args):
    ev = None if args.offline else Evidence(os.path.join(HERE, "evidence_cache.json"))
    if args.v3:
        pool = SourcePool(ev, cache_path=os.path.join(HERE, "eval", "sources_cache.json")) if ev else None
        return EpistemicAgentV3(args.db, evidence=ev, pool=pool, verbose=False)
    if args.v1:
        return EpistemicAgent(args.db, evidence=ev, verbose=False)
    pool = SourcePool(ev, cache_path=os.path.join(HERE, "eval", "sources_cache.json")) if ev else None
    return EpistemicAgentV2(args.db, evidence=ev, pool=pool, verbose=False)


class State:
    def __init__(self, args):
        self.args = args
        self.agent = make_agent(args)
        self.version = "v3" if args.v3 else ("v1" if args.v1 else "v2")

    def snapshot(self, reply=None, decision=None):
        ag = self.agent
        beliefs = []
        for b in ag.store.all():
            beliefs.append({
                "question": b.question, "claim": b.claim, "status": b.status,
                "support": round(b.support, 3), "source_type": b.source_type,
                "provenance": b.provenance, "alternatives": b.alternatives or [],
            })
        rejected = [{"question": q, "proposed": p, "kind": k, "reason": r, "score": s}
                    for q, p, k, r, s, ts in ag.store.rejected()]
        last = None
        if ag.last:
            last = {"question": ag.last.question, "answer": ag.last.answer,
                    "confidence": ag.last.confidence, "abstained": ag.last.abstained,
                    "from_memory": ag.last.from_memory}
        sources = (getattr(ag, "last_sources", []) or []) if decision else []
        tally = None
        if getattr(ag, "last_tally", None):
            tally = {"breakdown": ag.last_tally.breakdown(), "table": ag.last_tally.table(),
                     "margin": ag.last_tally.margin, "winner": ag.last_tally.winner}
        return {
            "version": self.version, "reply": reply, "decision": decision, "last": last,
            "trace": list(ag.trace), "sources": sources, "tally": tally,
            "beliefs": beliefs, "rejected": rejected,
            "self": ag.selfmodel.report() if hasattr(ag, "selfmodel") else None,
        }


STATE = None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print("[web]", fmt % args)

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            with open(PAGE, "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8")
        if path == "/api/state":
            return self._send(200, json.dumps(STATE.snapshot()))
        self._send(404, json.dumps({"error": "not found"}))

    def do_POST(self):
        path = urlparse(self.path).path
        n = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(n) or b"{}")
        if path == "/api/reset":
            STATE.agent = make_agent(STATE.args)
            STATE.agent.trace = []
            STATE.agent.last_sources = []
            return self._send(200, json.dumps(STATE.snapshot(reply="New session. Belief store kept.")))
        if path == "/api/clear":
            if os.path.exists(STATE.args.db):
                os.remove(STATE.args.db)
            STATE.agent = make_agent(STATE.args)
            STATE.agent.trace = []
            STATE.agent.last_sources = []
            return self._send(200, json.dumps(STATE.snapshot(reply="Belief store cleared.")))
        msg = (payload.get("message") or "").strip()
        if not msg:
            return self._send(400, json.dumps({"error": "empty message"}))
        ag = STATE.agent
        kind = payload.get("kind") or "auto"
        challenge = kind == "challenge" or (
            kind == "auto" and ag.last and (
                msg.lower().startswith(("no", "wrong", "actually", "are you sure", "nope"))
                or not msg.endswith("?")))
        if challenge and ag.last:
            reply, decision = ag.challenge(msg)
        else:
            turn = ag.answer(msg)
            reply, decision = turn.answer, {
                "decision": "abstain" if turn.abstained else ("memory" if turn.from_memory else "answer"),
                "confidence": turn.confidence,
            }
        return self._send(200, json.dumps(STATE.snapshot(reply=reply, decision=decision)))


def main():
    global STATE
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="beliefs.db")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", "7860")))
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--v1", action="store_true")
    ap.add_argument("--v3", action="store_true")
    args = ap.parse_args()
    STATE = State(args)
    httpd = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Epistemic demo ({STATE.version}) on http://127.0.0.1:{args.port}", flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
