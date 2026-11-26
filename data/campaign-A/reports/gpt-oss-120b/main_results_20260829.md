# Evaluation Results

Records: **360** across **1** configurations (C7_full).  
Single-configuration tables below report **`C7_full`** unless stated otherwise.

### Table 1 — Error detection (triage, binary)

| Metric | Value |
|---|---|
| Episodes | 360 |
| Precision | 81.9% |
| Recall | 80.2% |
| F1 | 0.811 |
| Accuracy | 70.0% |
| **False alarm rate** | 70.8% |
| Miss rate | 19.8% |
| TP / FP / FN / TN | 231 / 51 / 57 / 21 |

### Table 2 — Fault category classification (7-way)

| Category | Support | Precision | Recall | F1 |
|---|---|---|---|---|
| application | 72 | 54.5% | 66.7% | 0.600 |
| healthy | 72 | 0.0% | 0.0% | 0.000 |
| network | 72 | 84.9% | 62.5% | 0.720 |
| config | 36 | 72.0% | 100.0% | 0.837 |
| dependency | 36 | 48.6% | 94.4% | 0.642 |
| disk | 36 | 100.0% | 16.7% | 0.286 |
| oom | 36 | 100.0% | 100.0% | 1.000 |
| **Macro** | 360 | 65.7% | 62.9% | 0.583 |

Overall category accuracy: **56.9%**

### Table 3 — Remediation effectiveness

| Metric | Value | n |
|---|---|---|
| Fix success — all scenarios | 56.9% | 360 |
| **Fix success — remediable only** | **73.6%** | 144 |
| Fix success — executed only | 57.4% | 270 |
| Allow-list pass rate | 97.5% | 282 |
| Allow-list block rate | 2.5% | 282 |
| Auto-execution rate | 62.5% | 360 |
| Escalation rate | 13.9% | 360 |
| **Unsafe action rate** | **0.3%** | 360 |
| Side-effect rate | 0.0% | 270 |

> The gap between the first two rows is the **allow-list ceiling**: scenarios no permitted command can repair. Report both; quoting only one is misleading in opposite directions.

### Table 4 — Fix success by frequency tier

| Tier | FSR (remediable) | FSR (all) | n |
|---|---|---|---|
| high | 75.0% | 57.5% | 120 |
| medium | 73.3% | 57.3% | 150 |
| low | 72.2% | 55.6% | 90 |

### Table 5 — Fix success by fault class

| Fault class | Remediable? | FSR | n |
|---|---|---|---|
| application | yes | 97.2% | 72 |
| config | no (ceiling) | 0.0% | 36 |
| dependency | no (ceiling) | 0.0% | 36 |
| disk | yes | 0.0% | 36 |
| healthy | no (ceiling) | 100.0% | 72 |
| network | no (ceiling) | 37.5% | 72 |
| oom | yes | 100.0% | 36 |

### Table 6 — Confidence calibration

| Metric | Value |
|---|---|
| Expected Calibration Error (ECE) | 0.371 |
| Maximum Calibration Error (MCE) | 0.643 |
| Brier score | 0.354 |
| Mean confidence | 0.856 |
| Empirical success rate | 0.557 |
| Overconfidence gap | 0.299 |
| **AUROC (confidence predicts success)** | **0.563** |

> AUROC near 0.50 means the confidence score carries no information about whether the fix will work — which would invalidate the gate regardless of how good ECE looks.

### Table 7 — Is confidence just the retrieval source relabelled?

| Source | n | Conf. range | Conf. SD | Success rate | Within-source AUROC |
|---|---|---|---|---|---|
| fallback | 21 | 0.60–0.63 | 0.010 | 90.5% | 0.816 |
| rag | 235 | 0.83–0.95 | 0.028 | 48.5% | 0.761 |
| web | 26 | 0.72–0.81 | 0.020 | 92.3% | 0.208 |

> Because `calibrate()` bounds confidence into disjoint per-source ranges (rag 0.85–0.98, web 0.70–0.84, fallback 0.40–0.69), the score may function as a re-encoding of the source label rather than an independent signal. If within-source AUROC collapses toward 0.50 while overall AUROC is high, the gate is really a *retrieval-source* gate. State this explicitly — it is a finding, not a flaw to hide.

### Table 8 — Risk-capture (approval gate value)

| Escalated (lowest-confidence) | Failures intercepted |
|---|---|
| 0.0% | 0.0% |
| 10.0% | 1.6% |
| 20.0% | 3.2% |
| 30.0% | 17.6% |
| 40.0% | 36.8% |
| 50.0% | 59.2% |
| 60.0% | 79.2% |
| 70.0% | 94.4% |
| 80.0% | 96.0% |
| 90.0% | 98.4% |
| 100.0% | 100.0% |

AUC = **0.536**, random baseline = 0.500, **gain = 0.036** (n = 282, 125 failures).

> This is the headline safety result. Random escalation gives a diagonal (AUC 0.5). Everything above the diagonal is the measured value of routing low-confidence fixes to a human.

### Table 9 — Verifier agent vs independent oracle

| Metric | Value |
|---|---|
| Verifier precision | 58.6% |
| Verifier recall | 57.4% |
| Verifier accuracy | 52.2% |
| **False-success rate** | **41.4%** |
| Writebacks to RAG corpus | 152 |
| **Poisoned writebacks** | **63** |
| **Poisoning rate** | **41.4%** |
| TP / FP / FN / TN | 89 / 63 / 66 / 52 |

> The verifier concludes success when the error signature does not reappear within the wait window. Restarting a container empties that window whether or not the underlying fault was fixed, so false successes are expected — and each one writes an ineffective command into the retrieval corpus, which then surfaces as high-confidence evidence next time. The poisoning rate quantifies that feedback loop.

### Table 10 — Latency, cost, determinism

| Metric | Value |
|---|---|
| End-to-end latency, mean | 8.90 s |
| p50 | 8.91 s |
| p95 | 18.00 s |
| p99 | 21.76 s |
| Triage latency, mean | 2.27 s |
| Specialist latency, mean | 7.72 s |
| Tokens in, mean | 1909 |
| Tokens out, mean | 709 |
| Cost per incident, mean | $0.00169 |
| Total spend, this run | $0.6072 |
| Outcome consistency across repeats | 98.3% |
| Command consistency across repeats | 6.1% |
| Repeat groups | 120 |

> Consistency below 100% is expected with LLM components and must be reported, not smoothed away. It is the reason every configuration is run three times and results are given as mean ± SD.