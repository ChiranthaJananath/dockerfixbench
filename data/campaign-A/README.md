# Campaign A evaluation reports

Campaign A was executed from 29 to 31 August 2026 with the original agent (log-silence verifier, local 3B triage model). The three specialist models were served by Ollama on the same host as Campaign B, with the agent, Ollama and pgvector in separate Docker containers. One model ran per day, and each model's main and ablation runs ran back to back:

| Model | Date | Main run (test split) | Ablation (validation split) |
|---|---|---|---|
| GPT-OSS-120B | 29 Aug 2026 | 360 episodes | 480 episodes |
| Nemotron-3-Super | 30 Aug 2026 | 360 episodes | 480 episodes |
| Llama-3.3-70B | 31 Aug 2026 | 360 episodes | 480 episodes |

That is 2,520 episodes in total. The main run is 120 test scenarios × 3 runs. The ablation is 40 validation scenarios × 4 configurations × 3 runs.

## Contents

| Path | Contents |
|---|---|
| `reports/<model>/main_results_<date>.md` | Harness report for the main run (full system) |
| `reports/<model>/ablation_results_<date>.md` | Harness report for the ablation; tables 1–10 report the full configuration, table 11 the ablation ladder |
| `original/` | The same six reports exactly as exported from the evaluation host (CRLF line endings, original file names) |

Campaign A is available as these aggregate reports, not as per-episode records. Each report contains the confusion counts (TP / FP / FN / TN) from which the paper's derived Campaign A figures are computed. Run `python3 analysis/check_campaign_a.py` to print every Campaign A number reported in the paper; its output is in `analysis/expected_output_campaign_a.txt`.

## Notes for readers

* **Configuration names.** The harness labels the ablation configurations `C0_deterministic`, `C5_adaptive_rag`, `C6_calibrated` and `C7_full`. The paper calls them A0, A-rag, A-cal and A-full.
* **McNemar p-values.** The p-values in table 11 compare each configuration with `C0_deterministic`, with Holm–Bonferroni correction.
* **Cost rows.** The "Cost per incident" and "Total spend" rows are nominal estimates computed by the harness from token counts and a built-in price table. All inference ran locally, so no money was spent on inference.
* **Report notes.** The quoted notes in the reports (lines starting with `>`) are generic guidance text printed by the harness, not results.
