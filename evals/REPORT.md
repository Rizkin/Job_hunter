# Fit scoring eval

- Generated: 2026-09-30T16:33:53
- Mode: offline (JH_LLM_FAKE: keyword rubric)
- JDs: 32 (15 labeled fit), fake persona
- Threshold: 0.6

**Precision 1.00, recall 1.00** (TP 15, FP 0, FN 0, TN 17)

Caveat: the labels and the offline keyword rubric were written by the same author, so offline numbers are optimistic. The number that matters is the live run on the screen model (`uv run jh eval --live`).

## Threshold sweep

| threshold | precision | recall |
|---|---|---|
| 0.4 | 0.83 | 1.00 |
| 0.5 | 0.88 | 1.00 |
| 0.6 | 1.00 | 1.00 |
| 0.7 | 1.00 | 0.93 |
| 0.8 | 1.00 | 0.87 |
| 0.9 | 1.00 | 0.60 |

## Per JD

| id | cluster | label | predicted | score | first reason |
|---|---|---|---|---|---|
| ae-01 | analytics_engineer | fit | fit | 0.75 | score 0.75 >= threshold 0.6 |
| ae-02 | analytics_engineer | fit | fit | 1.00 | score 1.00 >= threshold 0.6 |
| ae-03 | analytics_engineer | fit | fit | 0.95 | score 0.95 >= threshold 0.6 |
| ae-04 | analytics_engineer | no_fit | no_fit | 0.44 | score 0.44 < threshold 0.6 |
| ae-05 | analytics_engineer | no_fit | no_fit | - | too junior: asks 1+ years (your floor 3) |
| ae-06 | analytics_engineer | no_fit | no_fit | - | location abroad (Remote - United States): needs a work visa |
| ae-07 | analytics_engineer | fit | fit | 0.88 | score 0.88 >= threshold 0.6 |
| ae-08 | analytics_engineer | no_fit | no_fit | - | salary too low: stated max 18 LPA < floor 30 LPA |
| bi-01 | bi_developer | fit | fit | 0.85 | score 0.85 >= threshold 0.6 |
| bi-02 | bi_developer | fit | fit | 0.96 | score 0.96 >= threshold 0.6 |
| bi-03 | bi_developer | no_fit | no_fit | 0.56 | score 0.56 < threshold 0.6 |
| bi-04 | bi_developer | no_fit | no_fit | - | blocked company: Blocked Corp |
| bi-05 | bi_developer | fit | fit | 1.00 | score 1.00 >= threshold 0.6 |
| bi-06 | bi_developer | no_fit | no_fit | 0.50 | score 0.50 < threshold 0.6 |
| de-01 | data_engineer | fit | fit | 1.00 | score 1.00 >= threshold 0.6 |
| de-02 | data_engineer | no_fit | no_fit | 0.05 | keyword pre-score 0.05 < 0.25 (no LLM call) |
| de-03 | data_engineer | no_fit | no_fit | 0.17 | keyword pre-score 0.17 < 0.25 (no LLM call) |
| de-04 | data_engineer | fit | fit | 0.88 | score 0.88 >= threshold 0.6 |
| de-05 | data_engineer | no_fit | no_fit | - | location abroad (London, UK): needs a work visa |
| de-06 | data_engineer | no_fit | no_fit | - | dealbreaker: 'commission only' |
| de-07 | data_engineer | no_fit | no_fit | - | too senior: asks 18+ years (your ceiling 15) |
| al-01 | analytics_lead | fit | fit | 1.00 | score 1.00 >= threshold 0.6 |
| al-02 | analytics_lead | fit | fit | 0.63 | score 0.63 >= threshold 0.6 |
| al-03 | analytics_lead | no_fit | no_fit | 0.00 | keyword pre-score 0.00 < 0.25 (no LLM call) |
| al-04 | analytics_lead | fit | fit | 0.85 | score 0.85 >= threshold 0.6 |
| ds-01 | data_scientist | no_fit | no_fit | 0.00 | keyword pre-score 0.00 < 0.25 (no LLM call) |
| ds-02 | data_scientist | no_fit | no_fit | 0.00 | keyword pre-score 0.00 < 0.25 (no LLM call) |
| ds-03 | data_scientist | fit | fit | 1.00 | score 1.00 >= threshold 0.6 |
| da-01 | data_analyst | fit | fit | 0.98 | score 0.98 >= threshold 0.6 |
| da-02 | data_analyst | no_fit | no_fit | - | dealbreaker: 'unpaid' |
| da-03 | data_analyst | no_fit | no_fit | 0.20 | keyword pre-score 0.20 < 0.25 (no LLM call) |
| da-04 | data_analyst | fit | fit | 1.00 | score 1.00 >= threshold 0.6 |

Re-run: `uv run jh --fake-llm eval` (offline) or `uv run jh eval --live` (real screen model, counts against your budget).
