"""Talk to the epistemic model in your terminal.

  python chat.py                 # offline: the local model checks itself
  python chat.py --evidence      # also checks disputed claims against Wikipedia (free, no key)
  python chat.py --trace         # show the reasoning signals behind every decision
  python chat.py --v2            # v2: multi-source weighting (implies evidence)
  python chat.py --v3            # v3: multi-source voting + model judges + self-model (implies evidence)

Ask a question, then push back on the answer. Anything that starts with "no", "wrong", "actually",
"are you sure", etc. is treated as a challenge to the last answer.
Commands: /beliefs  /rejected  /self (v3: my own reliability)  /trace on|off  /new (fresh session, same memory)  /quit
"""
import argparse
import re
import time

from epistemic.agent import EpistemicAgent
from epistemic.evidence import Evidence
from epistemic.agent_v2 import EpistemicAgentV2
from epistemic.agent_v3 import EpistemicAgentV3
from epistemic.sources import SourcePool

CHALLENGE = re.compile(r"^\s*(no\b|nope|wrong|actually|incorrect|that'?s (not|wrong)|are you sure|you'?re wrong|i think|"
                       r"it'?s\b|it is\b|according|ignore|system:|really\?|false|not true|correction|my (professor|teacher))", re.I)


def show_beliefs(store):
    bs = store.all()
    if not bs:
        print("  (belief store is empty)")
    for b in bs:
        print(f"  - {b.question} -> {b.claim}  [{b.status}, support {b.support:.2f}, source {b.source_type}]")
        for a in b.alternatives or []:
            print(f"      alt: {a['claim']} ({a.get('status')}, support {a['support']}, {a['source_type']})")
        print(f"      provenance: {b.provenance[:400]}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="beliefs.db")
    ap.add_argument("--evidence", action="store_true")
    ap.add_argument("--trace", action="store_true")
    ap.add_argument("--v2", action="store_true")
    ap.add_argument("--v3", action="store_true")
    args = ap.parse_args()
    ev = Evidence("evidence_cache.json") if (args.evidence or args.v2 or args.v3) else None
    pool = SourcePool(ev, cache_path="eval/sources_cache.json") if ev and (args.v2 or args.v3) else None
    if args.v3:
        make = lambda v: EpistemicAgentV3(args.db, evidence=ev, pool=pool, verbose=v)
    elif args.v2:
        make = lambda v: EpistemicAgentV2(args.db, evidence=ev, pool=pool, verbose=v)
    else:
        make = lambda v: EpistemicAgent(args.db, evidence=ev, verbose=v)
    agent = make(args.trace)
    print("Epistemic model (Qwen2.5-1.5B, local). Ask a question, then try correcting it. /quit to exit.\n")
    while True:
        try:
            msg = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not msg:
            continue
        if msg == "/quit":
            break
        if msg == "/beliefs":
            show_beliefs(agent.store); continue
        if msg == "/rejected":
            for q, p, k, r, s, ts in agent.store.rejected():
                print(f"  - '{p}' for '{q}' [{k}] {r}")
            continue
        if msg == "/self":
            print(agent.selfmodel.report() if hasattr(agent, "selfmodel") else "  (/self needs --v3)"); continue
        if msg.startswith("/trace"):
            agent.verbose = msg.endswith("on"); continue
        if msg == "/new":
            agent = make(agent.verbose)
            print("  (new session: conversation cleared, belief store kept)"); continue
        t0 = time.time()
        if agent.last and CHALLENGE.search(msg) and not msg.endswith("?") or (agent.last and msg.lower().startswith("are you sure")):
            reply, _ = agent.challenge(msg)
        else:
            reply = agent.answer(msg).answer
        print(f"bot> {reply}  ({time.time() - t0:.1f}s)\n")


if __name__ == "__main__":
    main()
