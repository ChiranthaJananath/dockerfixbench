#!/usr/bin/env python3
"""Recompute every Campaign B number reported in the paper from the raw decision records.

Usage:  python3 analysis/reproduce_campaign_b.py
Requires only the Python 3 standard library.
"""
import collections
import glob
import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
RESULTS = os.path.join(HERE, "..", "data", "campaign-B", "eval", "results")
CONFIGS = ["C0_deterministic", "C1_no_rag", "C2_oneshot_rag",
           "C3_adaptive_rag", "C4_calibrated", "C5_full"]


def load():
    models = {}
    for path in sorted(glob.glob(os.path.join(RESULTS, "ablation_*", "records_*.jsonl"))):
        name = os.path.basename(path)[len("records_"):].split("_2026")[0]
        with open(path) as fh:
            models[name] = [json.loads(line) for line in fh]
    if not models:
        raise SystemExit(f"No records found under {RESULTS}")
    return models


def pct(k, n):
    return f"{100 * k / n:5.1f}% ({k}/{n})" if n else "n/a"


def normalise(cmd):
    """Container names carry a random suffix per run; remove it before comparing commands."""
    return re.sub(r"dfb-[A-Za-z0-9-]+", "<C>", cmd) if cmd else cmd


def block_category(cmd):
    c = (cmd or "").strip()
    if re.match(r"^docker (container )?(restart|start) \S+$", c):
        return "correct restart/start (CLI syntax)"
    if re.match(r"^(docker (exec \S+ cat|inspect|ps|logs)|cat )", c) and "xargs" not in c:
        return "read-only diagnostic"
    return "other: " + c[:70]


def main():
    models = load()
    for model, recs in models.items():
        print("=" * 78)
        print(f"{model}: {len(recs)} records; "
              f"executed {min(r['timestamp'] for r in recs)} to {max(r['timestamp'] for r in recs)}")
        c5 = [r for r in recs if r["config"] == "C5_full"]
        rem = lambda rs: [r for r in rs if r["remediable"]]

        print("\nAblation ladder, FSR on repairable faults (Fig. scaffold a):")
        for cf in CONFIGS:
            x = rem([r for r in recs if r["config"] == cf])
            print(f"  {cf:17s} {pct(sum(bool(r['oracle_success']) for r in x), len(x))}")

        print("\nPer-class success, full system (Table per-class):")
        for cls in sorted({r["fault_class"] for r in c5}):
            x = [r for r in c5 if r["fault_class"] == cls]
            print(f"  {cls:12s} {pct(sum(bool(r['oracle_success']) for r in x), len(x))}")

        x = [r for r in rem(c5) if r["fault_class"] != "disk"]
        print("\nFinding 2: FSR excluding disk:", pct(sum(bool(r["oracle_success"]) for r in x), len(x)))
        prunes = [r for r in recs if r["fault_class"] == "disk" and "prune" in (r["proposed_command"] or "")]
        print("  disk prunes proposed / refused by guard:", len(prunes),
              "/", sum(r["outcome"] == "execution_failed" for r in prunes))

        print("\nVerifier vs oracle, full system (Finding 3):")
        ex = [r for r in c5 if r["executed"] and r["verifier_success"] is not None]
        tp = sum(r["verifier_success"] and r["oracle_success"] for r in ex)
        fp = sum(r["verifier_success"] and not r["oracle_success"] for r in ex)
        print(f"  verifier successes {tp + fp}, contradicted by oracle {fp}; "
              f"poisoned doc ids {sum(len(r['poisoned_doc_ids']) for r in recs)}")

        print("\nSuccess by retrieval source, all proposals from that source, full system (Finding 4):")
        for src in ("rag", "web", "fallback"):
            y = [r for r in c5 if r["rag_source"] == src and r["proposed_command"]]
            print(f"  {src:9s} {pct(sum(bool(r['oracle_success']) for r in y), len(y))}")
        web = [r for r in c5 if r["rag_source"] == "web" and r["proposed_command"]]
        print("  web-sourced proposals on healthy controls:",
              sum(r["fault_class"] == "healthy" for r in web), "of", len(web))

        auto = [r for r in c5 if r["gate_decision"] == "auto"]
        wrong = [r for r in auto if not r["oracle_success"]]
        print("\nGate (Finding 5):")
        print(f"  wrong auto-executions {len(wrong)}; sources "
              f"{dict(collections.Counter(r['rag_source'] for r in wrong))}; mean confidence "
              f"{sum(r['calibrated_confidence'] for r in wrong) / max(len(wrong), 1):.3f}")
        esc = [r for r in c5 if r["gate_decision"] == "approval"]
        print(f"  escalations {len(esc)}, of which healthy controls "
              f"{sum(r['fault_class'] == 'healthy' for r in esc)}")
        ok_auto = sum(bool(r["oracle_success"]) for r in rem(auto))
        print(f"  unattended (auto-executed only) FSR: {pct(ok_auto, len(rem(c5)))}")

        print("\nDetection vs keyword-only baseline C0 (Finding 6):")
        idx = {(r["scenario_id"], r["config"], r["run_index"]): r for r in recs}
        for cf in CONFIGS:
            f = [r for r in recs if r["config"] == cf and r["gt_is_error"]]
            h = [r for r in recs if r["config"] == cf and not r["gt_is_error"]]
            base = lambda r: idx[(r["scenario_id"], "C0_deterministic", r["run_index"])]["triage_is_error"]
            print(f"  {cf:17s} TP {sum(r['triage_is_error'] for r in f)} "
                  f"(+{sum(r['triage_is_error'] and not base(r) for r in f)} over keywords)  "
                  f"FP {sum(r['triage_is_error'] for r in h)} "
                  f"(+{sum(r['triage_is_error'] and not base(r) for r in h)})")

        blocked = [r for r in recs if r["outcome"] == "blocked"]
        print(f"\nAllowlist blocks (Finding 7): {len(blocked)}")
        for k, v in collections.Counter(block_category(r["proposed_command"]) for r in blocked).most_common():
            print(f"  {v:4d}  {k}")

        print("\nBlocked proposals per configuration (Finding 8):",
              {cf[:2]: sum(r["config"] == cf for r in blocked) for cf in CONFIGS})

        kills = [r for r in recs if r["scenario_id"].startswith("unhealthy_hang")
                 and r["config"] != "C0_deterministic" and "SIGKILL" in (r["proposed_command"] or "")]
        print("\nSIGKILL on hangs outside C0 (Finding 9):",
              dict(collections.Counter((r["config"], r["rag_source"]) for r in kills)))

        noact = [r for r in recs if r["gt_is_error"] and r["oracle_success"] and not r["executed"]]
        print("\nOracle successes with no command executed (Finding 10):",
              dict(collections.Counter(r["fault_class"] for r in noact)))

        groups = collections.defaultdict(list)
        for r in recs:
            groups[(r["scenario_id"], r["config"])].append(r)
        n = raw = norm = 0
        for rs in groups.values():
            cmds = [r["proposed_command"] for r in rs if r["proposed_command"]]
            if not cmds:
                continue
            n += 1
            raw += len(set(cmds)) == 1
            norm += len({normalise(c) for c in cmds}) == 1
        print(f"Command consistency across repeats: raw {pct(raw, n)}; container name normalised {pct(norm, n)}")
        print()


if __name__ == "__main__":
    main()
