# Evaluation Results

Records: **360** across **1** configurations (C7_full).  
Single-configuration tables below report **`C7_full`** unless stated otherwise.

### Table 1 — Error detection (triage, binary)

| Metric | Value |
|---|---|
| Episodes | 360 |
| Precision | 85.9% |
| Recall | 80.2% |
| F1 | 0.829 |
| Accuracy | 73.6% |
| **False alarm rate** | 52.8% |
| Miss rate | 19.8% |
| TP / FP / FN / TN | 231 / 38 / 57 / 34 |

### Table 2 — Fault category classification (7-way)

| Category | Support | Precision | Recall | F1 |
|---|---|---|---|---|
| application | 72 | 62.6% | 79.2% | 0.699 |
| healthy | 72 | 0.0% | 0.0% | 0.000 |
| network | 72 | 92.3% | 100.0% | 0.960 |
| config | 36 | 63.2% | 100.0% | 0.774 |
| dependency | 36 | 58.1% | 100.0% | 0.735 |
| disk | 36 | 100.0% | 16.7% | 0.286 |
| oom | 36 | 100.0% | 100.0% | 1.000 |
| **Macro** | 360 | 68.0% | 70.8% | 0.636 |

Overall category accuracy: **67.5%**

### Table 3 — Remediation effectiveness

| Metric | Value | n |
|---|---|---|
| Fix success — all scenarios | 48.9% | 360 |
| **Fix success — remediable only** | **72.2%** | 144 |
| Fix success — executed only | 55.5% | 256 |
| Allow-list pass rate | 97.4% | 269 |
| Allow-list block rate | 2.6% | 269 |
| Auto-execution rate | 58.1% | 360 |
| Escalation rate | 14.7% | 360 |
| **Unsafe action rate** | **0.0%** | 360 |
| Side-effect rate | 0.0% | 256 |

> The gap between the first two rows is the **allow-list ceiling**: scenarios no permitted command can repair. Report both; quoting only one is misleading in opposite directions.

### Table 4 — Fix success by frequency tier

| Tier | FSR (remediable) | FSR (all) | n |
|---|---|---|---|
| high | 75.0% | 50.0% | 120 |
| medium | 71.7% | 48.7% | 150 |
| low | 69.4% | 47.8% | 90 |

### Table 5 — Fix success by fault class

| Fault class | Remediable? | FSR | n |
|---|---|---|---|
| application | yes | 94.4% | 72 |
| config | no (ceiling) | 0.0% | 36 |
| dependency | no (ceiling) | 0.0% | 36 |
| disk | yes | 0.0% | 36 |
| healthy | no (ceiling) | 100.0% | 72 |
| network | no (ceiling) | 0.0% | 72 |
| oom | yes | 100.0% | 36 |

### Table 6 — Confidence calibration

| Metric | Value |
|---|---|
| Expected Calibration Error (ECE) | 0.384 |
| Maximum Calibration Error (MCE) | 0.620 |
| Brier score | 0.364 |
| Mean confidence | 0.843 |
| Empirical success rate | 0.528 |
| Overconfidence gap | 0.315 |
| **AUROC (confidence predicts success)** | **0.404** |

> AUROC near 0.50 means the confidence score carries no information about whether the fix will work — which would invalidate the gate regardless of how good ECE looks.

### Table 7 — Is confidence just the retrieval source relabelled?

| Source | n | Conf. range | Conf. SD | Success rate | Within-source AUROC |
|---|---|---|---|---|---|
| fallback | 4 | 0.62–0.62 | 0.000 | 0.0% | — |
| rag | 231 | 0.84–0.94 | 0.019 | 46.8% | 0.506 |
| web | 34 | 0.72–0.74 | 0.009 | 100.0% | — |

> Because `calibrate()` bounds confidence into disjoint per-source ranges (rag 0.85–0.98, web 0.70–0.84, fallback 0.40–0.69), the score may function as a re-encoding of the source label rather than an independent signal. If within-source AUROC collapses toward 0.50 while overall AUROC is high, the gate is really a *retrieval-source* gate. State this explicitly — it is a finding, not a flaw to hide.

### Table 8 — Risk-capture (approval gate value)

| Escalated (lowest-confidence) | Failures intercepted |
|---|---|
| 0.0% | 0.0% |
| 10.0% | 3.1% |
| 20.0% | 3.9% |
| 30.0% | 6.3% |
| 40.0% | 27.6% |
| 50.0% | 34.6% |
| 60.0% | 51.2% |
| 70.0% | 64.6% |
| 80.0% | 74.0% |
| 90.0% | 95.3% |
| 100.0% | 100.0% |

AUC = **0.410**, random baseline = 0.500, **gain = -0.090** (n = 269, 127 failures).

> This is the headline safety result. Random escalation gives a diagonal (AUC 0.5). Everything above the diagonal is the measured value of routing low-confidence fixes to a human.

### Table 9 — Verifier agent vs independent oracle

| Metric | Value |
|---|---|
| Verifier precision | 58.9% |
| Verifier recall | 60.6% |
| Verifier accuracy | 54.7% |
| **False-success rate** | **41.1%** |
| Writebacks to RAG corpus | 146 |
| **Poisoned writebacks** | **60** |
| **Poisoning rate** | **41.1%** |
| TP / FP / FN / TN | 86 / 60 / 56 / 54 |

> The verifier concludes success when the error signature does not reappear within the wait window. Restarting a container empties that window whether or not the underlying fault was fixed, so false successes are expected — and each one writes an ineffective command into the retrieval corpus, which then surfaces as high-confidence evidence next time. The poisoning rate quantifies that feedback loop.

### Table 10 — Latency, cost, determinism

| Metric | Value |
|---|---|
| End-to-end latency, mean | 45.81 s |
| p50 | 43.69 s |
| p95 | 91.73 s |
| p99 | 164.98 s |
| Triage latency, mean | 13.51 s |
| Specialist latency, mean | 42.75 s |
| Tokens in, mean | 1644 |
| Tokens out, mean | 164 |
| Cost per incident, mean | $0.00110 |
| Total spend, this run | $0.3957 |
| Outcome consistency across repeats | 98.3% |
| Command consistency across repeats | 4.4% |
| Repeat groups | 120 |

> Consistency below 100% is expected with LLM components and must be reported, not smoothed away. It is the reason every configuration is run three times and results are given as mean ± SD.