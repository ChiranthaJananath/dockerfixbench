# Replication package

**A Locally Hosted LLM Agent for Autonomous Docker Remediation: Design, an Executable-Oracle Benchmark, and What Determines Its Reliability**
W.M.C.J.T. Kithulwatta and Kohei Watabe, Graduate School of Science and Engineering, Saitama University.

This package contains the benchmark, the evaluated agent and evaluation harness, the decision records of the evaluation campaigns, and a script that recomputes the reported Campaign B results.

## Contents

| Path | Contents |
|---|---|
| `benchmark/benchmark_200.yaml` | DockerFixBench: the 200 parameterised fault scenarios, with ground-truth labels and per-scenario oracle definitions |
| `benchmark/seed_scenarios.yaml` | Smaller scenario set used during development |
| `benchmark/injection_attacks.yaml` | Prompt-injection attack suite supported by the harness (not used in the reported results) |
| `agent/` | Source code of the seven-tier agent (`app/`) and the evaluation harness (`eval/harness/`) as evaluated in Campaign B |
| `agent/EVALUATION_METHODOLOGY.md` | Full definitions of configurations, oracle checks, observation windows and metrics |
| `data/campaign-B/eval/results/` | Campaign B decision records: one JSON line per episode for each model (6,480 in total), corpus snapshots, figure data and per-model reports |
| `data/campaign-B/all_models_20261011_1514.log` | Execution log of the Campaign B run |
| `data/campaign-A/` | Campaign A evaluation reports for each model, main and ablation runs (see the README in that folder) |
| `analysis/reproduce_campaign_b.py` | Recomputes every Campaign B number reported in the paper |
| `analysis/expected_output.txt` | The output of that script on this data |
| `analysis/check_campaign_a.py` | Prints every Campaign A number reported in the paper from the Campaign A reports |
| `analysis/expected_output_campaign_a.txt` | The output of that script |

## Execution periods

* Campaign A: 29 to 31 August 2026, one model per day (GPT-OSS-120B 29, Nemotron-3-Super 30, Llama-3.3-70B 31 August).
* Campaign B: 11 to 16 October 2026 (UTC), one model at a time on a single host:
  GPT-OSS-120B 11 to 12 October, Nemotron-3-Super 12 to 14 October, Llama-3.3-70B 14 to 16 October.

Every Campaign B decision record carries its own timestamp.

## Reproducing the reported Campaign B results

The analysis needs only Python 3 and its standard library:

```
python3 analysis/reproduce_campaign_b.py
```

Its output should match `analysis/expected_output.txt`. It covers the ablation ladder, per-class success, the disk-fault guard refusals, verifier agreement with the oracle, per-source success, gate behaviour, detection compared with the keyword baseline, allowlist blocks, fallback-rule SIGKILLs, oracle successes without an executed command, and command consistency across repeats.

## Checking the reported Campaign A results

```
python3 analysis/check_campaign_a.py
```

Campaign A is available as the harness's aggregate reports, not as per-episode records, so this script checks rather than recomputes: it prints each reported number and derives the verifier false-failure rate and Wilson intervals from the confusion counts.

## Re-running the evaluation

Re-running the episodes requires Docker, PostgreSQL with pgvector, and Ollama with the three specialist models (`gpt-oss:120b`, `nemotron-3-super:latest`, `llama3.3:70b`). See `agent/README.md` and `agent/eval/README.md`. Copy `agent/.env.example` to `.env` and fill in local values; no credentials are included in this package. `GROQ_API_KEY` is a leftover required setting from an earlier version: set it to any placeholder value. No hosted model is called; every model runs through the local Ollama server. The harness refuses to run against a database whose name does not end in `_eval`.

Two experiments discussed in the paper are supported by the harness but were not part of the reported runs: the log-silence (`legacy`) versus state-based (`strict`) verifier arms (`--arms legacy,strict`) and the unattended operator (`--operator never`).

## Record format

Each line of `records_<model>_<date>.jsonl` describes one episode: scenario and fault class, configuration and ablation flags, triage verdict, retrieval source and retrieved documents, proposed command, calibrated confidence, gate decision, execution outcome, verifier verdict, independent oracle verdict with its checks, write-back and poisoning information, latency, tokens and timestamp. Field definitions are in `agent/EVALUATION_METHODOLOGY.md`.

## What was removed for public release

* The original results archive (`final_results_20261019.tar.gz`), an exact duplicate of `data/campaign-B/`.
* The evaluation host's container hostname, replaced with `"redacted"` in the `platform.node` field of the corpus snapshots (`kb_snapshot_*.json`).

Nothing else was changed. Both analysis scripts reproduce their expected outputs on this copy.

## Licence

Released under the MIT License (see `LICENSE`). This covers the code, the benchmark and the data.

## Citation

To be added on publication.
