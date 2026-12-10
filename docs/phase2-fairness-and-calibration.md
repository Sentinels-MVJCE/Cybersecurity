# Phase 2 Fairness Model, Provisional Difficulty Mapping & Recalibration

## Logistic Item Response Model
For each question $i$ with numeric difficulty $b_i$ and candidate ability $a \in \{-1, 0, +1\}$:

$$P(\text{correct} \mid a, b_i) = \frac{1}{1 + e^{-(a - b_i)}}$$

The expected score of a paper at ability $a$ is the sum of $P(a, b_i)$ over its $K$ questions (default $K = 90$). For each of the three ability levels **independently**, fairness spread across all $M$ papers in a batch (default $M = 500$) is:

$$\text{spread}(a) = \max_{p} S_p(a) - \min_{p} S_p(a)$$

Target spread is configurable (`fairness_target_spread`, default `0.5` marks). Ability levels are never compared against each other.

> **Important Honesty Note**: Fairness metrics in Phase 2 are evaluated relative to provisional categorical difficulty mappings (`EASY = -1.0`, `MEDIUM = 0.0`, `HARD = +1.0` by default), which are **not empirically calibrated**. Therefore, Phase 2 establishes **model fairness** under those provisional parameters, not empirically proven psychometric fairness.

## Per-Question Recalibration Without Schema Changes
`questions.difficulty_value` (`FLOAT NULL`) stores an optional per-question numeric IRT difficulty override:
1. When `questions.difficulty_value IS NULL`, the batch engine falls back to the active `GenerationConfig.difficulty_map_json` value for `question.difficulty` (`EASY` / `MEDIUM` / `HARD`).
2. Once historical exam response data is collected, item calibration (e.g., 1PL/Rasch MLE) can update `questions.difficulty_value` directly via `PATCH /api/admin/questions/{id}/difficulty-value` without changing the database schema.
3. Because `compute_question_bank_snapshot_hash` includes `difficulty_value`, any recalibration automatically produces a new snapshot hash and new batch idempotency key while preserving historical batch snapshots.
