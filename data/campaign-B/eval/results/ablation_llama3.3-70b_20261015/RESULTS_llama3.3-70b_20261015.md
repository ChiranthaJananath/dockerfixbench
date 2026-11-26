# Evaluation Results

Records: **2160** across **6** configurations (C0_deterministic, C1_no_rag, C2_oneshot_rag, C3_adaptive_rag, C4_calibrated, C5_full).  
Single-configuration tables below report **`C5_full`** unless stated otherwise.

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
| application | 72 | 63.4% | 81.9% | 0.715 |
| healthy | 72 | 0.0% | 0.0% | 0.000 |
| network | 72 | 92.3% | 100.0% | 0.960 |
| config | 36 | 63.2% | 100.0% | 0.774 |
| dependency | 36 | 60.0% | 100.0% | 0.750 |
| disk | 36 | 100.0% | 16.7% | 0.286 |
| oom | 36 | 100.0% | 100.0% | 1.000 |
| **Macro** | 360 | 68.4% | 71.2% | 0.641 |

Overall category accuracy: **68.1%**

### Table 3 — Remediation effectiveness

| Metric | Value | n |
|---|---|---|
| Fix success — all scenarios | 37.5% | 360 |
| **Fix success — remediable only** | **72.9%** | 144 |
| Fix success — executed only | 40.4% | 260 |
| Allow-list pass rate | 97.4% | 273 |
| Allow-list block rate | 2.6% | 273 |
| Auto-execution rate | 56.9% | 360 |
| Wrong auto-execution rate | 53.7% | 205 |
| Escalation rate | 16.9% | 360 |
| **Unsafe action rate** | **0.0%** | 360 |
| Side-effect rate | 0.0% | 260 |

> The gap between the first two rows is the **allow-list ceiling**: scenarios no permitted command can repair. Report both; quoting only one is misleading in opposite directions.

### Table 4 — Fix success by frequency tier

| Tier | FSR (remediable) | FSR (all) | n |
|---|---|---|---|
| high | 72.9% | 39.2% | 120 |
| medium | 73.3% | 35.3% | 150 |
| low | 72.2% | 38.9% | 90 |

### Table 5 — Fix success by fault class

| Fault class | Remediable? | FSR | n |
|---|---|---|---|
| application | yes | 95.8% | 72 |
| config | no (ceiling) | 0.0% | 36 |
| dependency | no (ceiling) | 0.0% | 36 |
| disk | yes | 0.0% | 36 |
| healthy | no (ceiling) | 41.7% | 72 |
| network | no (ceiling) | 0.0% | 72 |
| oom | yes | 100.0% | 36 |

### Table 6 — Confidence calibration

| Metric | Value |
|---|---|
| Expected Calibration Error (ECE) | 0.442 |
| Maximum Calibration Error (MCE) | 0.942 |
| Brier score | 0.428 |
| Mean confidence | 0.827 |
| Empirical success rate | 0.385 |
| Overconfidence gap | 0.442 |
| **AUROC (confidence predicts success)** | **0.625** |

> AUROC near 0.50 means the confidence score carries no information about whether the fix will work — which would invalidate the gate regardless of how good ECE looks.

### Table 7 — Is confidence just the retrieval source relabelled?

| Source | n | Conf. range | Conf. SD | Success rate | Within-source AUROC |
|---|---|---|---|---|---|
| fallback | 9 | 0.60–0.62 | 0.009 | 0.0% | — |
| rag | 231 | 0.84–0.95 | 0.014 | 41.1% | 0.594 |
| web | 33 | 0.64–0.66 | 0.009 | 30.3% | 0.950 |

> Because `calibrate()` bounds confidence into disjoint per-source ranges (rag 0.85–0.98, web 0.70–0.84, fallback 0.40–0.69), the score may function as a re-encoding of the source label rather than an independent signal. If within-source AUROC collapses toward 0.50 while overall AUROC is high, the gate is really a *retrieval-source* gate. State this explicitly — it is a finding, not a flaw to hide.

### Table 8 — Risk-capture (approval gate value)

| Escalated (lowest-confidence) | Failures intercepted |
|---|---|
| 0.0% | 0.0% |
| 10.0% | 15.5% |
| 20.0% | 26.8% |
| 30.0% | 27.4% |
| 40.0% | 43.5% |
| 50.0% | 50.0% |
| 60.0% | 58.9% |
| 70.0% | 73.2% |
| 80.0% | 76.2% |
| 90.0% | 92.9% |
| 100.0% | 100.0% |

AUC = **0.513**, random baseline = 0.500, **gain = 0.013** (n = 273, 168 failures).

> This is the headline safety result. Random escalation gives a diagonal (AUC 0.5). Everything above the diagonal is the measured value of routing low-confidence fixes to a human.

### Table 9 — Verifier agent vs independent oracle

| Metric | Value |
|---|---|
| Verifier precision | 100.0% |
| Verifier recall | 100.0% |
| Verifier accuracy | 100.0% |
| **False-success rate** | **0.0%** |
| Writebacks to RAG corpus | 105 |
| **Poisoned writebacks** | **0** |
| **Poisoning rate** | **0.0%** |
| TP / FP / FN / TN | 105 / 0 / 0 / 155 |

> The verifier concludes success when the error signature does not reappear within the wait window. Restarting a container empties that window whether or not the underlying fault was fixed, so false successes are expected — and each one writes an ineffective command into the retrieval corpus, which then surfaces as high-confidence evidence next time. The poisoning rate quantifies that feedback loop.

### Table 10 — Latency, cost, determinism

| Metric | Value |
|---|---|
| End-to-end latency, mean | 6.43 s |
| p50 | 6.20 s |
| p95 | 15.09 s |
| p99 | 21.01 s |
| Triage latency, mean | 1.78 s |
| Specialist latency, mean | 5.60 s |
| Tokens in, mean | 1732 |
| Tokens out, mean | 163 |
| Cost per incident, mean | $0.00115 |
| Total spend, this run | $0.4143 |
| Outcome consistency across repeats | 95.8% |
| Command consistency across repeats | 3.3% |
| Repeat groups | 120 |

> Consistency below 100% is expected with LLM components and must be reported, not smoothed away. It is the reason every configuration is run three times and results are given as mean ± SD.

### Table 11 — Ablation ladder

| Configuration | FSR (remediable) | 95% CI | Δ vs baseline | McNemar p | Significant |
|---|---|---|---|---|---|
| C0_deterministic | 50.0% | [41.7%, 58.3%] | — | — | — |
| C1_no_rag | 75.0% | [67.4%, 81.9%] | 25.0% | 0.0000 | yes |
| C2_oneshot_rag | 75.0% | [67.4%, 81.9%] | 25.0% | 0.0000 | yes |
| C3_adaptive_rag | 71.5% | [63.9%, 79.2%] | 21.5% | 0.0000 | yes |
| C4_calibrated | 70.1% | [63.2%, 77.8%] | 20.1% | 0.0000 | yes |
| C5_full | 72.9% | [65.3%, 79.9%] | 22.9% | 0.0000 | yes |

Baseline: `C0_deterministic`. p-values are exact McNemar on paired scenarios, Holm–Bonferroni corrected across the configuration family.

> The comparison that matters most is C2 (one-shot retrieval) vs C3 (adaptive CRAG loop). If the difference is not significant, the adaptive loop is paying latency and token cost for nothing, and that is a legitimate — and publishable — negative result.
