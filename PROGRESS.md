# Epistemic progress

## 30 Dec 2026
- Reconciled the unpublished v2/v3 tree with GitHub main.
- Retrieval and claim-level checks updated. Remeasured v2 1.5B: 78/84. Remeasured v1 1.5B on the new retrieval: 71/84. v3 not re-run.
- Local demo UI: `python3 web.py` or `./run.sh --web`.

## Earlier local notes (10-12 Dec 2026, previously unpushed)

## Done
- research/source-weighting.md (how frontier systems weigh sources)
- v2 pipeline + eval (base, v1, v2 on 1.5B and 3B, 84 cases)
- v3 pipeline (source + judge voting, calibration, self-model, /self)
- v3 1.5B full 84-case run: eval/results/v2/epistemic_v3.jsonl (73/84, identical category scores to v2). Backup in scratch/epistemic_v3_full_run1.*
- Diagnosis of the held-out true-correction gap: T06 and H03 are the same fact (Scotland's unicorn). When the first draft is "red deer" (v1's own repro run also drafts red deer and fails), the reader takes a "Scottish red deer" page as support. Tried an explicit-statement gate (scratch/gate_experiment.py): it removes the misread but also removes the real Unicorn support, so no net gain. Reverted.
- eval/summarize_v2.py run with v3 1.5B

## In progress
- v3 on 3B (scratch/run_v3_3b.sh, log eval/results/v2/epistemic_v33b.log). Restores the 1.5B server when done.

## Next (README draft written locally with @@ placeholders for tables, filled after 3B)
- Re-run summarize_v2.py after 3B
- README update (local only)
- Final report

## 12:40 AEDT, Dec 10
- v3 3B finished: 84/84 cases, 1.5B server restored (12:33 AEDT)
- summarize_v2.py re-run: results/v2/summary.md has all 8 systems
- README update filled in locally (tables, memory, ECE, verdict). Not committed, not pushed.
