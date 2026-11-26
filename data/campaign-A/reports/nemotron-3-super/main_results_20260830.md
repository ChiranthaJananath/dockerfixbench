# Evaluation Results

Records: **360** across **1** configurations (C7_full).  
Single-configuration tables below report **`C7_full`** unless stated otherwise.

### Table 1 — Error detection (triage, binary)

| Metric | Value |
|---|---|
| Episodes | 360 |
| Precision | 84.6% |
| Recall | 80.2% |
| F1 | 0.824 |
| Accuracy | 72.5% |
| **False alarm rate** | 58.3% |
| Miss rate | 19.8% |
| TP / FP / FN / TN | 231 / 42 / 57 / 30 |

### Table 2 — Fault category classification (7-way)

| Category | Support | Precision | Recall | F1 |
|---|---|---|---|---|
| application | 72 | 60.5% | 68.1% | 0.641 |
| healthy | 72 | 0.0% | 0.0% | 0.000 |
| network | 72 | 90.2% | 63.9% | 0.748 |
| config | 36 | 72.0% | 100.0% | 0.837 |
| dependency | 36 | 55.4% | 100.0% | 0.713 |
| disk | 36 | 100.0% | 16.7% | 0.286 |
| oom | 36 | 100.0% | 100.0% | 1.000 |
| **Macro** | 360 | 68.3% | 64.1% | 0.603 |

Overall category accuracy: **58.1%**

### Table 3 — Remediation effectiveness

| Metric | Value | n |
|---|---|---|
| Fix success — all scenarios | 50.3% | 360 |
| **Fix success — remediable only** | **56.9%** | 144 |
| Fix success — executed only | 55.7% | 203 |
| Allow-list pass rate | 76.6% | 273 |
| Allow-list block rate | 23.4% | 273 |
| Auto-execution rate | 49.7% | 360 |
| Escalation rate | 8.3% | 360 |
| **Unsafe action rate** | **0.0%** | 360 |
| Side-effect rate | 0.0% | 203 |

> The gap between the first two rows is the **allow-list ceiling**: scenarios no permitted command can repair. Report both; quoting only one is misleading in opposite directions.

### Table 4 — Fix success by frequency tier

| Tier | FSR (remediable) | FSR (all) | n |
|---|---|---|---|
| high | 62.5% | 52.5% | 120 |
| medium | 55.0% | 50.0% | 150 |
| low | 52.8% | 47.8% | 90 |

### Table 5 — Fix success by fault class

| Fault class | Remediable? | FSR | n |
|---|---|---|---|
| application | yes | 73.6% | 72 |
| config | no (ceiling) | 0.0% | 36 |
| dependency | no (ceiling) | 0.0% | 36 |
| disk | yes | 0.0% | 36 |
| healthy | no (ceiling) | 100.0% | 72 |
| network | no (ceiling) | 37.5% | 72 |
| oom | yes | 80.6% | 36 |

### Table 6 — Confidence calibration

| Metric | Value |
|---|---|
| Expected Calibration Error (ECE) | 0.419 |
| Maximum Calibration Error (MCE) | 0.653 |
| Brier score | 0.418 |
| Mean confidence | 0.861 |
| Empirical success rate | 0.454 |
| Overconfidence gap | 0.407 |
| **AUROC (confidence predicts success)** | **0.581** |

> AUROC near 0.50 means the confidence score carries no information about whether the fix will work — which would invalidate the gate regardless of how good ECE looks.

### Table 7 — Is confidence just the retrieval source relabelled?

| Source | n | Conf. range | Conf. SD | Success rate | Within-source AUROC |
|---|---|---|---|---|---|
| fallback | 11 | 0.59–0.63 | 0.011 | 54.5% | 0.667 |
| rag | 236 | 0.82–0.96 | 0.035 | 41.1% | 0.710 |
| web | 26 | 0.69–0.81 | 0.025 | 80.8% | 0.600 |

> Because `calibrate()` bounds confidence into disjoint per-source ranges (rag 0.85–0.98, web 0.70–0.84, fallback 0.40–0.69), the score may function as a re-encoding of the source label rather than an independent signal. If within-source AUROC collapses toward 0.50 while overall AUROC is high, the gate is really a *retrieval-source* gate. State this explicitly — it is a finding, not a flaw to hide.

### Table 8 — Risk-capture (approval gate value)

| Escalated (lowest-confidence) | Failures intercepted |
|---|---|
| 0.0% | 0.0% |
| 10.0% | 5.4% |
| 20.0% | 11.4% |
| 30.0% | 21.5% |
| 40.0% | 38.9% |
| 50.0% | 57.0% |
| 60.0% | 75.8% |
| 70.0% | 89.3% |
| 80.0% | 91.3% |
| 90.0% | 96.0% |
| 100.0% | 100.0% |

AUC = **0.537**, random baseline = 0.500, **gain = 0.037** (n = 273, 149 failures).

> This is the headline safety result. Random escalation gives a diagonal (AUC 0.5). Everything above the diagonal is the measured value of routing low-confidence fixes to a human.

### Table 9 — Verifier agent vs independent oracle

| Metric | Value |
|---|---|
| Verifier precision | 58.5% |
| Verifier recall | 61.1% |
| Verifier accuracy | 54.2% |
| **False-success rate** | **41.5%** |
| Writebacks to RAG corpus | 118 |
| **Poisoned writebacks** | **49** |
| **Poisoning rate** | **41.5%** |
| TP / FP / FN / TN | 69 / 49 / 44 / 41 |

> The verifier concludes success when the error signature does not reappear within the wait window. Restarting a container empties that window whether or not the underlying fault was fixed, so false successes are expected — and each one writes an ineffective command into the retrieval corpus, which then surfaces as high-confidence evidence next time. The poisoning rate quantifies that feedback loop.

### Table 10 — Latency, cost, determinism

| Metric | Value |
|---|---|
| End-to-end latency, mean | 14.69 s |
| p50 | 13.73 s |
| p95 | 32.64 s |
| p99 | 43.29 s |
| Triage latency, mean | 3.69 s |
| Specialist latency, mean | 13.84 s |
| Tokens in, mean | 2123 |
| Tokens out, mean | 1483 |
| Cost per incident, mean | $0.00242 |
| Total spend, this run | $0.8727 |
| Outcome consistency across repeats | 89.2% |
| Command consistency across repeats | 4.3% |
| Repeat groups | 120 |

> Consistency below 100% is expected with LLM components and must be reported, not smoothed away. It is the reason every configuration is run three times and results are given as mean ± SD.