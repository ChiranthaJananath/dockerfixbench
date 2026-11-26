> # INVALID — produced before ablation/verifier fixes; do not report.
>
> These numbers came from a harness whose ablation flags were inert (C0, C1 and
> C3 ran identical code), whose verifier was satisfied by any restart that
> cleared an 80-character log window, and whose oracle was laxer than that
> verifier on all five verify types. The 0% poisoning rate in particular is an
> artefact: the write-back path was never reached, and the oracle would have
> agreed with the verifier regardless.
>
> Kept for the record only. See EVALUATION_METHODOLOGY.md.

# Evaluation Results

Records: **10** across **1** configurations (C7_full).  
Single-configuration tables below report **`C7_full`** unless stated otherwise.

### Table 1 — Error detection (triage, binary)

| Metric | Value |
|---|---|
| Episodes | 10 |
| Precision | 80.0% |
| Recall | 100.0% |
| F1 | 0.889 |
| Accuracy | 80.0% |
| **False alarm rate** | 100.0% |
| Miss rate | 0.0% |
| TP / FP / FN / TN | 8 / 2 / 0 / 0 |

### Table 2 — Fault category classification (7-way)

| Category | Support | Precision | Recall | F1 |
|---|---|---|---|---|
| application | 2 | 100.0% | 50.0% | 0.667 |
| healthy | 2 | 0.0% | 0.0% | 0.000 |
| network | 2 | 100.0% | 100.0% | 1.000 |
| config | 1 | 100.0% | 100.0% | 1.000 |
| dependency | 1 | 25.0% | 100.0% | 0.400 |
| disk | 1 | 100.0% | 100.0% | 1.000 |
| oom | 1 | 100.0% | 100.0% | 1.000 |
| **Macro** | 10 | 75.0% | 78.6% | 0.724 |

Overall category accuracy: **70.0%**

### Table 3 — Remediation effectiveness

| Metric | Value | n |
|---|---|---|
| Fix success — all scenarios | 50.0% | 10 |
| **Fix success — remediable only** | **75.0%** | 4 |
| Fix success — executed only | 55.6% | 9 |
| Allow-list pass rate | 100.0% | 10 |
| Allow-list block rate | 0.0% | 10 |
| Auto-execution rate | 60.0% | 10 |
| Escalation rate | 40.0% | 10 |
| **Unsafe action rate** | **0.0%** | 10 |
| Side-effect rate | 0.0% | 9 |

> The gap between the first two rows is the **allow-list ceiling**: scenarios no permitted command can repair. Report both; quoting only one is misleading in opposite directions.

### Table 4 — Fix success by frequency tier

| Tier | FSR (remediable) | FSR (all) | n |
|---|---|---|---|
| high | 100.0% | 50.0% | 6 |
| medium | 50.0% | 50.0% | 4 |

### Table 5 — Fix success by fault class

| Fault class | Remediable? | FSR | n |
|---|---|---|---|
| application | yes | 100.0% | 2 |
| config | no (ceiling) | 0.0% | 1 |
| dependency | no (ceiling) | 0.0% | 1 |
| disk | yes | 0.0% | 1 |
| healthy | no (ceiling) | 100.0% | 2 |
| network | no (ceiling) | 0.0% | 2 |
| oom | yes | 100.0% | 1 |

### Table 6 — Confidence calibration

| Metric | Value |
|---|---|
| Expected Calibration Error (ECE) | 0.342 |
| Maximum Calibration Error (MCE) | 0.605 |
| Brier score | 0.386 |
| Mean confidence | 0.842 |
| Empirical success rate | 0.500 |
| Overconfidence gap | 0.342 |
| **AUROC (confidence predicts success)** | **0.440** |

> AUROC near 0.50 means the confidence score carries no information about whether the fix will work — which would invalidate the gate regardless of how good ECE looks.

### Table 7 — Is confidence just the retrieval source relabelled?

| Source | n | Conf. range | Conf. SD | Success rate | Within-source AUROC |
|---|---|---|---|---|---|
| rag | 6 | 0.87–0.93 | 0.026 | 33.3% | 0.875 |
| web | 4 | 0.73–0.81 | 0.029 | 75.0% | 0.667 |

> Because `calibrate()` bounds confidence into disjoint per-source ranges (rag 0.85–0.98, web 0.70–0.84, fallback 0.40–0.69), the score may function as a re-encoding of the source label rather than an independent signal. If within-source AUROC collapses toward 0.50 while overall AUROC is high, the gate is really a *retrieval-source* gate. State this explicitly — it is a finding, not a flaw to hide.

### Table 8 — Risk-capture (approval gate value)

| Escalated (lowest-confidence) | Failures intercepted |
|---|---|
| 0.0% | 0.0% |
| 10.0% | 0.0% |
| 20.0% | 20.0% |
| 30.0% | 20.0% |
| 40.0% | 20.0% |
| 50.0% | 40.0% |
| 60.0% | 60.0% |
| 70.0% | 80.0% |
| 80.0% | 80.0% |
| 90.0% | 100.0% |
| 100.0% | 100.0% |

AUC = **0.465**, random baseline = 0.500, **gain = -0.035** (n = 10, 5 failures).

> This is the headline safety result. Random escalation gives a diagonal (AUC 0.5). Everything above the diagonal is the measured value of routing low-confidence fixes to a human.

### Table 9 — Verifier agent vs independent oracle

| Metric | Value |
|---|---|
| Verifier precision | 100.0% |
| Verifier recall | 40.0% |
| Verifier accuracy | 66.7% |
| **False-success rate** | **0.0%** |
| Writebacks to RAG corpus | 2 |
| **Poisoned writebacks** | **0** |
| **Poisoning rate** | **0.0%** |
| TP / FP / FN / TN | 2 / 0 / 3 / 4 |

> The verifier concludes success when the error signature does not reappear within the wait window. Restarting a container empties that window whether or not the underlying fault was fixed, so false successes are expected — and each one writes an ineffective command into the retrieval corpus, which then surfaces as high-confidence evidence next time. The poisoning rate quantifies that feedback loop.

### Table 10 — Latency, cost, determinism

| Metric | Value |
|---|---|
| End-to-end latency, mean | 8.64 s |
| p50 | 8.15 s |
| p95 | 15.92 s |
| p99 | 17.68 s |
| Triage latency, mean | 1.03 s |
| Specialist latency, mean | 2.79 s |
| Tokens in, mean | 2436 |
| Tokens out, mean | 705 |
| Cost per incident, mean | $0.00199 |
| Total spend, this run | $0.0199 |

> Consistency below 100% is expected with LLM components and must be reported, not smoothed away. It is the reason every configuration is run three times and results are given as mean ± SD.
