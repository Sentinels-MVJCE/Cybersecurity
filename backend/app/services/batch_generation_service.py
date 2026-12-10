"""Pure deterministic Phase 2 batch paper generation, fairness/overlap optimization, and independent validation."""

from __future__ import annotations

import math
import time
import uuid
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

from app.services.exceptions import InvalidGenerationConfigError

ALGORITHM_VERSION = "greedy-swap-1.0.0"
ABILITIES = (-1.0, 0.0, 1.0)
DEFAULT_DIFFICULTY_MAP: dict[str, float] = {
    "EASY": -1.0,
    "MEDIUM": 0.0,
    "HARD": 1.0,
}
PAPER_UUID_NAMESPACE = uuid.UUID("a3e7f48b-8a61-4d3d-9a4e-9a423c77e100")


class InfeasibleBatchError(Exception):
    """Raised during pre-flight checks when constraints cannot be satisfied."""


class BatchValidationError(Exception):
    """Raised by the independent validator if any paper violates any constraint."""


class BatchCancelledError(Exception):
    """Raised when a running batch job is cancelled by an administrator."""


@dataclass(frozen=True)
class EligibleQuestion:
    id: int
    public_id: str
    topic_id: int
    topic_name: str
    setter_id: int
    setter_username: str
    difficulty: str
    difficulty_value: float
    status: str
    text: str
    option_a: str
    option_b: str
    option_c: str
    option_d: str
    correct_option: str
    security_status: str = "ACTIVE"
    has_confirmed_leak: bool = False


def is_eligible_question_record(
    q: EligibleQuestion,
    *,
    suspected_policy: str = "EXCLUDE",
) -> bool:
    """Pure equivalent of the single eligibility gate for decoupled batch generation/validation."""
    if q.status != "APPROVED":
        return False
    if q.has_confirmed_leak:
        return False
    if q.security_status == "ACTIVE":
        return True
    if q.security_status == "SUSPECTED" and suspected_policy.upper() == "ALLOW":
        return True
    return False


@dataclass(frozen=True)
class BatchConfigSpec:
    public_id: str
    version: int
    num_papers: int
    questions_per_paper: int
    topic_quotas: dict[int, int]
    max_per_setter: int
    difficulty_map: dict[str, float]
    fairness_target_spread: float = 0.5
    max_question_usage: int | None = None
    usage_cap_buffer: int = 2
    max_pairwise_overlap: int | None = None
    overlap_is_hard: bool = False
    suspected_policy: str = "EXCLUDE"


@dataclass(frozen=True)
class AbilityFairnessStats:
    ability: float
    min_score: float
    max_score: float
    mean_score: float
    spread: float
    target_spread: float
    target_met: bool


@dataclass(frozen=True)
class OverlapStats:
    usage_min: int
    usage_max: int
    effective_usage_cap_by_topic: dict[int, int]
    max_pairwise_overlap: int
    pairwise_limit: int | None
    overlap_is_hard: bool
    usage_cap_met: bool
    pairwise_limit_met: bool
    notes: str | None


@dataclass(frozen=True)
class BatchGenerationOutput:
    paper_question_indices: list[list[int]]
    paper_question_ids: list[list[int]]
    fairness_by_ability: list[AbilityFairnessStats]
    overall_fairness_target_met: bool
    fairness_explanation: str | None
    overlap_stats: OverlapStats
    topic_distribution: dict[str, int]
    setter_distribution: dict[str, int]
    difficulty_distribution: dict[str, int]
    duration_ms: int


def deterministic_paper_public_id(idempotency_key: str, paper_index: int) -> str:
    """Derive a reproducible UUIDv5 public_id from idempotency_key and 1-based paper_index."""
    return str(uuid.uuid5(PAPER_UUID_NAMESPACE, f"{idempotency_key}:{paper_index}"))


def effective_topic_usage_cap(
    *,
    num_papers: int,
    topic_quota: int,
    topic_pool_size: int,
    explicit_cap: int | None,
    buffer: int,
) -> int:
    if explicit_cap is not None:
        return explicit_cap
    if topic_pool_size <= 0:
        return 0
    avg_usage = (num_papers * topic_quota) / topic_pool_size
    return math.ceil(avg_usage) + max(0, buffer)


def check_batch_feasibility(
    questions: Sequence[EligibleQuestion],
    config: BatchConfigSpec,
    topic_names: dict[int, str],
) -> dict[int, int]:
    """Run strict pre-flight checks before generating any paper.

    Returns effective usage cap per topic_id if feasible, or raises InfeasibleBatchError.
    """
    if config.num_papers <= 0:
        raise InfeasibleBatchError("num_papers must be greater than 0")
    if config.questions_per_paper <= 0:
        raise InfeasibleBatchError("questions_per_paper must be greater than 0")
    if config.max_per_setter <= 0:
        raise InfeasibleBatchError("max_per_setter must be greater than 0")
    if config.fairness_target_spread <= 0:
        raise InfeasibleBatchError("fairness_target_spread must be greater than 0")

    quota_sum = sum(config.topic_quotas.values())
    if quota_sum != config.questions_per_paper:
        raise InfeasibleBatchError(
            f"questions_per_paper ({config.questions_per_paper}) != "
            f"sum of per-topic quotas ({quota_sum})"
        )

    approved = [
        q
        for q in questions
        if is_eligible_question_record(q, suspected_policy=config.suspected_policy)
    ]
    by_topic: dict[int, list[EligibleQuestion]] = {tid: [] for tid in config.topic_quotas}
    for q in approved:
        if q.topic_id in by_topic:
            by_topic[q.topic_id].append(q)

    usage_caps: dict[int, int] = {}
    all_eligible_setters: set[int] = set()
    setter_per_paper_capacity: Counter[int] = Counter()

    for tid, quota in sorted(config.topic_quotas.items()):
        t_name = topic_names.get(tid, f"Topic {tid}")
        if quota < 0:
            raise InfeasibleBatchError(f"Topic '{t_name}' quota cannot be negative")
        if quota == 0:
            usage_caps[tid] = 0
            continue

        pool = by_topic.get(tid, [])
        pool_size = len(pool)
        if pool_size < quota:
            diff_counts = Counter(q.difficulty for q in pool)
            raise InfeasibleBatchError(
                f"Topic '{t_name}': eligible approved questions ({pool_size}) < required per topic ({quota}); "
                f"by difficulty: EASY={diff_counts.get('EASY', 0)}, "
                f"MEDIUM={diff_counts.get('MEDIUM', 0)}, HARD={diff_counts.get('HARD', 0)}"
            )

        setter_counts_in_topic = Counter(q.setter_id for q in pool)
        distinct_setters_t = len(setter_counts_in_topic)
        max_from_setters_t = sum(
            min(cnt, config.max_per_setter) for cnt in setter_counts_in_topic.values()
        )
        if distinct_setters_t * config.max_per_setter < quota or max_from_setters_t < quota:
            raise InfeasibleBatchError(
                f"Topic '{t_name}': distinct setters ({distinct_setters_t}) x max_per_setter "
                f"({config.max_per_setter}) cannot supply {quota} questions"
            )

        cap_t = effective_topic_usage_cap(
            num_papers=config.num_papers,
            topic_quota=quota,
            topic_pool_size=pool_size,
            explicit_cap=config.max_question_usage,
            buffer=config.usage_cap_buffer,
        )
        if cap_t * pool_size < config.num_papers * quota:
            raise InfeasibleBatchError(
                f"Topic '{t_name}': usage cap ({cap_t}) x pool ({pool_size}) = "
                f"{cap_t * pool_size} < required selections ({config.num_papers * quota})"
            )
        usage_caps[tid] = cap_t

        for sid, cnt in setter_counts_in_topic.items():
            all_eligible_setters.add(sid)
            setter_per_paper_capacity[sid] += min(cnt, quota)

    total_distinct_setters = len(all_eligible_setters)
    if total_distinct_setters * config.max_per_setter < config.questions_per_paper:
        raise InfeasibleBatchError(
            f"Distinct setters ({total_distinct_setters}) x max_per_setter ({config.max_per_setter}) = "
            f"{total_distinct_setters * config.max_per_setter} < questions_per_paper ({config.questions_per_paper})"
        )

    global_paper_setter_capacity = sum(
        min(config.max_per_setter, cap) for cap in setter_per_paper_capacity.values()
    )
    if global_paper_setter_capacity < config.questions_per_paper:
        raise InfeasibleBatchError(
            f"Per-paper setter cap ({config.max_per_setter}) limits maximum questions per paper "
            f"to {global_paper_setter_capacity}, below required {config.questions_per_paper}"
        )

    # Global batch capacity considering setter caps and usage caps
    setter_batch_cap: Counter[int] = Counter()
    for tid, quota in config.topic_quotas.items():
        if quota <= 0:
            continue
        cap_t = usage_caps[tid]
        for q in by_topic[tid]:
            setter_batch_cap[q.setter_id] += cap_t

    total_batch_setter_capacity = sum(
        min(config.num_papers * config.max_per_setter, cap)
        for cap in setter_batch_cap.values()
    )
    if total_batch_setter_capacity < config.num_papers * config.questions_per_paper:
        raise InfeasibleBatchError(
            f"Combined setter & usage caps limit batch to {total_batch_setter_capacity} question slots, "
            f"below required {config.num_papers * config.questions_per_paper}"
        )

    if config.overlap_is_hard and config.max_pairwise_overlap is not None and config.num_papers >= 2:
        # Lower bound on total pairwise intersections across all pairs via convexity (Jensen)
        total_pool = sum(len(by_topic[tid]) for tid, q in config.topic_quotas.items() if q > 0)
        total_picks = config.num_papers * config.questions_per_paper
        avg_u = total_picks / total_pool
        min_pair_sum = total_pool * (avg_u * (avg_u - 1.0)) / 2.0
        num_pairs = config.num_papers * (config.num_papers - 1) / 2.0
        min_avg_overlap = min_pair_sum / num_pairs
        if min_avg_overlap > config.max_pairwise_overlap + 1e-9:
            raise InfeasibleBatchError(
                f"Hard max_pairwise_overlap={config.max_pairwise_overlap} is mathematically infeasible: "
                f"minimum average pairwise overlap across {config.num_papers} papers is {min_avg_overlap:.2f}"
            )

    return usage_caps


def compute_expected_scores_matrix(
    questions: Sequence[EligibleQuestion],
    difficulty_map: dict[str, float],
) -> np.ndarray:
    """Compute (N, 3) matrix of P(correct) = 1 / (1 + exp(-(a - b))) for a in {-1, 0, +1}."""
    b_vals = np.array(
        [
            q.difficulty_value
            if q.difficulty_value is not None
            else difficulty_map[q.difficulty]
            for q in questions
        ],
        dtype=np.float64,
    )
    abilities = np.array(ABILITIES, dtype=np.float64)[None, :]  # (1, 3)
    return 1.0 / (1.0 + np.exp(-(abilities - b_vals[:, None])))


def validate_batch_independently(
    *,
    questions_by_id: dict[int, EligibleQuestion],
    paper_question_ids: Sequence[Sequence[int]],
    config: BatchConfigSpec,
    effective_usage_caps: dict[int, int],
) -> tuple[list[AbilityFairnessStats], OverlapStats]:
    """Independent post-generation validator completely decoupled from the optimizer.

    Verifies every hard constraint on every paper and independently recomputes
    expected scores, fairness spreads, question usage, and pairwise overlap.
    """
    if len(paper_question_ids) != config.num_papers:
        raise BatchValidationError(
            f"Expected {config.num_papers} papers, got {len(paper_question_ids)}"
        )

    num_papers = len(paper_question_ids)
    usage_counter: Counter[int] = Counter()
    all_q_ids = sorted(questions_by_id.keys())
    id_to_col = {qid: idx for idx, qid in enumerate(all_q_ids)}
    incidence = np.zeros((num_papers, len(all_q_ids)), dtype=np.float32)

    abilities = np.array(ABILITIES, dtype=np.float64)
    paper_scores = np.zeros((num_papers, 3), dtype=np.float64)

    for p_idx, qids in enumerate(paper_question_ids):
        if len(qids) != config.questions_per_paper:
            raise BatchValidationError(
                f"Paper {p_idx + 1} has {len(qids)} questions, expected {config.questions_per_paper}"
            )
        if len(set(qids)) != len(qids):
            raise BatchValidationError(f"Paper {p_idx + 1} contains duplicate questions")

        topic_counts: Counter[int] = Counter()
        setter_counts: Counter[int] = Counter()

        for qid in qids:
            q = questions_by_id.get(qid)
            if q is None:
                raise BatchValidationError(f"Paper {p_idx + 1} references unknown question {qid}")
            if not is_eligible_question_record(
                q, suspected_policy=config.suspected_policy
            ):
                raise BatchValidationError(
                    f"Paper {p_idx + 1} contains security-ineligible question "
                    f"({q.public_id}: status={q.status}, security_status={q.security_status})"
                )
            topic_counts[q.topic_id] += 1
            setter_counts[q.setter_id] += 1
            usage_counter[qid] += 1
            incidence[p_idx, id_to_col[qid]] = 1.0

            b_val = (
                q.difficulty_value
                if q.difficulty_value is not None
                else config.difficulty_map[q.difficulty]
            )
            paper_scores[p_idx] += 1.0 / (1.0 + np.exp(-(abilities - b_val)))

        for tid, req_quota in config.topic_quotas.items():
            actual_t = topic_counts.get(tid, 0)
            if actual_t != req_quota:
                raise BatchValidationError(
                    f"Paper {p_idx + 1} topic {tid} count {actual_t} != required {req_quota}"
                )
        extra_topics = set(topic_counts.keys()) - set(config.topic_quotas.keys())
        if extra_topics:
            raise BatchValidationError(
                f"Paper {p_idx + 1} contains unconfigured topics: {sorted(extra_topics)}"
            )

        for sid, s_cnt in setter_counts.items():
            if s_cnt > config.max_per_setter:
                raise BatchValidationError(
                    f"Paper {p_idx + 1} setter {sid} count {s_cnt} > max_per_setter {config.max_per_setter}"
                )

    # Check usage across eligible pool
    usage_values = [usage_counter.get(qid, 0) for qid in all_q_ids]
    usage_min = min(usage_values) if usage_values else 0
    usage_max = max(usage_values) if usage_values else 0

    usage_cap_violations: list[str] = []
    for qid, u_cnt in usage_counter.items():
        q = questions_by_id[qid]
        cap_t = effective_usage_caps.get(q.topic_id, 0)
        if cap_t > 0 and u_cnt > cap_t:
            usage_cap_violations.append(f"{q.public_id} ({u_cnt}>{cap_t})")
            if config.overlap_is_hard:
                raise BatchValidationError(
                    f"Question {q.public_id} usage {u_cnt} exceeds hard cap {cap_t}"
                )

    # Pairwise overlap via matrix product
    if num_papers >= 2:
        overlap_matrix = incidence @ incidence.T
        np.fill_diagonal(overlap_matrix, 0.0)
        max_pairwise_overlap = int(np.max(overlap_matrix))
    else:
        max_pairwise_overlap = 0

    pairwise_limit_met = (
        config.max_pairwise_overlap is None
        or max_pairwise_overlap <= config.max_pairwise_overlap
    )
    if config.overlap_is_hard and not pairwise_limit_met:
        raise BatchValidationError(
            f"Max pairwise overlap {max_pairwise_overlap} exceeds hard limit {config.max_pairwise_overlap}"
        )

    # Fairness stats independently per ability level
    fairness_stats: list[AbilityFairnessStats] = []
    for a_idx, ability in enumerate(ABILITIES):
        col = paper_scores[:, a_idx]
        min_s = float(np.min(col))
        max_s = float(np.max(col))
        mean_s = float(np.mean(col))
        spread = max_s - min_s
        fairness_stats.append(
            AbilityFairnessStats(
                ability=ability,
                min_score=round(min_s, 6),
                max_score=round(max_s, 6),
                mean_score=round(mean_s, 6),
                spread=round(spread, 6),
                target_spread=config.fairness_target_spread,
                target_met=(spread <= config.fairness_target_spread + 1e-9),
            )
        )

    notes_parts: list[str] = []
    if usage_cap_violations:
        notes_parts.append(
            f"{len(usage_cap_violations)} question(s) exceeded soft usage cap (e.g. {usage_cap_violations[0]})"
        )
    if not pairwise_limit_met:
        notes_parts.append(
            f"Max pairwise overlap {max_pairwise_overlap} exceeded soft limit {config.max_pairwise_overlap}"
        )

    overlap_stats = OverlapStats(
        usage_min=usage_min,
        usage_max=usage_max,
        effective_usage_cap_by_topic=dict(effective_usage_caps),
        max_pairwise_overlap=max_pairwise_overlap,
        pairwise_limit=config.max_pairwise_overlap,
        overlap_is_hard=config.overlap_is_hard,
        usage_cap_met=(len(usage_cap_violations) == 0),
        pairwise_limit_met=pairwise_limit_met,
        notes="; ".join(notes_parts) if notes_parts else None,
    )
    return fairness_stats, overlap_stats


def generate_batch_papers(
    *,
    eligible_questions: Sequence[EligibleQuestion],
    config: BatchConfigSpec,
    topic_names: dict[int, str],
    seed: int,
    progress_cb: Callable[[int, int, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> BatchGenerationOutput:
    """Deterministically generate and optimize a batch of exam papers using seeded greedy + local swaps."""
    start_t = time.perf_counter()
    usage_caps = check_batch_feasibility(eligible_questions, config, topic_names)

    # Sort deterministically by public_id so iteration order never depends on DB scan/set/dict order
    sorted_questions = sorted(
        (q for q in eligible_questions if q.status == "APPROVED" and q.topic_id in config.topic_quotas),
        key=lambda q: (q.public_id, q.id),
    )
    n_q = len(sorted_questions)
    questions_by_id = {q.id: q for q in sorted_questions}

    setter_ids_sorted = sorted({q.setter_id for q in sorted_questions})
    setter_to_idx = {sid: idx for idx, sid in enumerate(setter_ids_sorted)}
    n_setters = len(setter_ids_sorted)

    q_setter = np.array([setter_to_idx[q.setter_id] for q in sorted_questions], dtype=np.int32)
    q_prob = compute_expected_scores_matrix(sorted_questions, config.difficulty_map)  # (N, 3)

    active_topics = sorted(tid for tid, quota in config.topic_quotas.items() if quota > 0)
    topic_pools: list[np.ndarray] = []
    topic_quotas_arr: list[int] = []
    topic_caps_arr: list[int] = []
    topic_slices: list[tuple[int, int]] = []
    offset = 0
    for tid in active_topics:
        pool_indices = np.array(
            [idx for idx, q in enumerate(sorted_questions) if q.topic_id == tid],
            dtype=np.int32,
        )
        quota = config.topic_quotas[tid]
        topic_pools.append(pool_indices)
        topic_quotas_arr.append(quota)
        topic_caps_arr.append(usage_caps[tid])
        topic_slices.append((offset, offset + quota))
        offset += quota

    n_topics = len(active_topics)
    num_papers = config.num_papers
    k_per_paper = config.questions_per_paper

    # Precompute target expected score vector across all topics
    topic_mean_probs = np.array(
        [np.mean(q_prob[pool], axis=0) for pool in topic_pools],
        dtype=np.float64,
    )  # (T, 3)
    target_score = np.sum(
        topic_mean_probs * np.array(topic_quotas_arr, dtype=np.float64)[:, None],
        axis=0,
    )  # (3,)

    rng = np.random.Generator(np.random.PCG64(seed))

    paper_q = np.full((num_papers, k_per_paper), -1, dtype=np.int32)
    paper_scores = np.zeros((num_papers, 3), dtype=np.float64)
    paper_setter_counts = np.zeros((num_papers, n_setters), dtype=np.int16)
    q_usage = np.zeros(n_q, dtype=np.int32)

    # --- Stage 1: Seeded Constrained Greedy Construction ---
    if progress_cb:
        progress_cb(0, num_papers, "Constructing feasible examination papers")

    for p in range(num_papers):
        if cancel_check and cancel_check():
            raise BatchCancelledError("Generation cancelled by administrator")

        cur_score = np.zeros(3, dtype=np.float64)
        s_counts = paper_setter_counts[p]
        topic_order = rng.permutation(n_topics)
        cumulative_target = np.zeros(3, dtype=np.float64)

        for t_idx in topic_order:
            pool = topic_pools[t_idx]
            quota = topic_quotas_arr[t_idx]
            cap_t = topic_caps_arr[t_idx]
            sl_start, sl_end = topic_slices[t_idx]
            cumulative_target += topic_mean_probs[t_idx] * quota

            chosen_for_topic: list[int] = []
            chosen_mask = np.zeros(len(pool), dtype=bool)

            for step in range(quota):
                rem_after = quota - step - 1
                remaining_expected = rem_after * topic_mean_probs[t_idx]

                setter_ok = s_counts[q_setter[pool]] < config.max_per_setter
                avail_mask = (~chosen_mask) & setter_ok
                cap_ok_mask = avail_mask & (q_usage[pool] < cap_t)

                if np.any(cap_ok_mask):
                    cand_local = np.flatnonzero(cap_ok_mask)
                elif np.any(avail_mask) and not config.overlap_is_hard:
                    cand_local = np.flatnonzero(avail_mask)
                else:
                    # Repair within paper p by freeing a slot on an earlier filled topic
                    repaired = False
                    for prev_t in topic_order:
                        if prev_t == t_idx:
                            break
                        ps, pe = topic_slices[prev_t]
                        if paper_q[p, ps] < 0:
                            continue
                        prev_pool = topic_pools[prev_t]
                        prev_cap = topic_caps_arr[prev_t]
                        for slot in range(ps, pe):
                            old_q = int(paper_q[p, slot])
                            old_s = int(q_setter[old_q])
                            if not np.any((~chosen_mask) & (q_setter[pool] == old_s)):
                                continue
                            # Find replacement in prev_pool with another setter having capacity
                            rep_mask = (
                                (~np.isin(prev_pool, paper_q[p, ps:pe]))
                                & (s_counts[q_setter[prev_pool]] < config.max_per_setter)
                                & (q_usage[prev_pool] < prev_cap)
                            )
                            if not np.any(rep_mask) and not config.overlap_is_hard:
                                rep_mask = (~np.isin(prev_pool, paper_q[p, ps:pe])) & (
                                    s_counts[q_setter[prev_pool]] < config.max_per_setter
                                )
                            if np.any(rep_mask):
                                rep_cands = prev_pool[rep_mask]
                                rep_q = int(rep_cands[int(np.argmin(q_usage[rep_cands]))])
                                paper_q[p, slot] = rep_q
                                q_usage[old_q] -= 1
                                q_usage[rep_q] += 1
                                s_counts[old_s] -= 1
                                s_counts[q_setter[rep_q]] += 1
                                cur_score += q_prob[rep_q] - q_prob[old_q]
                                repaired = True
                                break
                        if repaired:
                            break
                    setter_ok = s_counts[q_setter[pool]] < config.max_per_setter
                    avail_mask = (~chosen_mask) & setter_ok
                    cap_ok_mask = avail_mask & (q_usage[pool] < cap_t)
                    cand_local = np.flatnonzero(cap_ok_mask if np.any(cap_ok_mask) else avail_mask)

                if len(cand_local) == 0:
                    raise InvalidGenerationConfigError(
                        f"Unable to construct paper {p + 1} without violating constraints"
                    )

                cand_q = pool[cand_local]
                # Steer toward cumulative_target without quadratic bias toward MEDIUM
                usage_ratio = q_usage[cand_q] / max(1, cap_t)
                residual = cumulative_target - (cur_score + remaining_expected + topic_mean_probs[t_idx])
                centered = q_prob[cand_q] - topic_mean_probs[t_idx]
                alignment_err = -np.sum(centered * residual, axis=1)
                jitter = rng.uniform(0.0, 0.05, size=len(cand_q))
                cost = 1.5 * usage_ratio + 6.0 * alignment_err + jitter

                best_pos = int(np.argmin(cost))
                local_idx = int(cand_local[best_pos])
                chosen_q = int(pool[local_idx])

                chosen_mask[local_idx] = True
                chosen_for_topic.append(chosen_q)
                q_usage[chosen_q] += 1
                s_counts[q_setter[chosen_q]] += 1
                cur_score += q_prob[chosen_q]

            paper_q[p, sl_start:sl_end] = chosen_for_topic

        paper_scores[p] = cur_score
        if progress_cb and ((p + 1) % 25 == 0 or (p + 1) == num_papers):
            progress_cb(p + 1, num_papers, f"Constructed {p + 1}/{num_papers} papers")

    # --- Stage 2: Vectorized Seeded Local Search Swaps (Fairness + Usage + Overlap) ---
    if num_papers >= 2:
        if progress_cb:
            progress_cb(num_papers, num_papers, "Optimizing multi-ability fairness and overlap")

        def current_spreads() -> np.ndarray:
            return np.max(paper_scores, axis=0) - np.min(paper_scores, axis=0)

        max_swap_iters = min(3000, max(800, num_papers * 5))
        for it in range(max_swap_iters):
            if cancel_check and (it % 200 == 0) and cancel_check():
                raise BatchCancelledError("Generation cancelled by administrator")

            spreads = current_spreads()
            max_spread = float(np.max(spreads))
            a_worst = int(np.argmax(spreads))
            batch_mean = np.mean(paper_scores, axis=0)

            over_cap = any(
                int(np.max(q_usage[pool])) > cap_t
                for pool, cap_t in zip(topic_pools, topic_caps_arr)
                if cap_t > 0
            )
            if max_spread <= min(0.25, config.fairness_target_spread * 0.6) and not over_cap:
                break

            topic_scan = rng.permutation(n_topics)

            if it % 2 == 0:
                p_high = int(np.argmax(paper_scores[:, a_worst]))
                p_low = int(np.argmin(paper_scores[:, a_worst]))
                if p_high == p_low:
                    continue

                diff_hi = np.abs(paper_scores[p_high] - batch_mean)
                diff_lo = np.abs(paper_scores[p_low] - batch_mean)
                err_high = float(np.max(diff_hi) ** 2 + 0.2 * np.sum(diff_hi ** 2))
                err_low = float(np.max(diff_lo) ** 2 + 0.2 * np.sum(diff_lo ** 2))
                p_extreme = p_high if err_high >= err_low else p_low
                p_other = p_low if p_extreme == p_high else p_high
                peer_candidates = [p_other, int(rng.integers(0, num_papers))]

                swapped = False
                for p_partner in peer_candidates:
                    if p_partner == p_extreme:
                        continue
                    d_ex = np.abs(paper_scores[p_extreme] - batch_mean)
                    d_pt = np.abs(paper_scores[p_partner] - batch_mean)
                    cur_obj_pair = float(
                        np.max(d_ex) ** 2 + 0.2 * np.sum(d_ex ** 2)
                        + np.max(d_pt) ** 2 + 0.2 * np.sum(d_pt ** 2)
                    )
                    s_ex = paper_setter_counts[p_extreme]
                    s_pt = paper_setter_counts[p_partner]
                    for t_idx in topic_scan:
                        sl_start, sl_end = topic_slices[t_idx]
                        qs_h = paper_q[p_extreme, sl_start:sl_end]
                        qs_l = paper_q[p_partner, sl_start:sl_end]
                        pos_h_list = np.flatnonzero(~np.isin(qs_h, qs_l))
                        pos_l_list = np.flatnonzero(~np.isin(qs_l, qs_h))
                        if len(pos_h_list) == 0 or len(pos_l_list) == 0:
                            continue

                        qhs = qs_h[pos_h_list]
                        qls = qs_l[pos_l_list]
                        shs = q_setter[qhs]
                        sls = q_setter[qls]
                        # (H, L) feasibility mask
                        same_s = shs[:, None] == sls[None, :]
                        feas = same_s | (
                            (s_ex[sls][None, :] < config.max_per_setter)
                            & (s_pt[shs][:, None] < config.max_per_setter)
                        )
                        if not np.any(feas):
                            continue

                        delta = q_prob[qls][None, :, :] - q_prob[qhs][:, None, :]  # (H, L, 3)
                        new_h = paper_scores[p_extreme] + delta
                        new_l = paper_scores[p_partner] - delta
                        dh = np.abs(new_h - batch_mean)
                        dl = np.abs(new_l - batch_mean)
                        new_obj = (
                            np.max(dh, axis=2) ** 2 + 0.2 * np.sum(dh ** 2, axis=2)
                            + np.max(dl, axis=2) ** 2 + 0.2 * np.sum(dl ** 2, axis=2)
                        )
                        gains = np.where(feas, cur_obj_pair - new_obj, -1.0)
                        best_flat = int(np.argmax(gains))
                        if float(gains.flat[best_flat]) > 1e-9:
                            ih, il = divmod(best_flat, len(pos_l_list))
                            ph_rel = int(pos_h_list[ih])
                            pl_rel = int(pos_l_list[il])
                            qh = int(qs_h[ph_rel])
                            ql = int(qs_l[pl_rel])
                            sh, sl_s = int(q_setter[qh]), int(q_setter[ql])
                            paper_q[p_extreme, sl_start + ph_rel] = ql
                            paper_q[p_partner, sl_start + pl_rel] = qh
                            paper_scores[p_extreme] += q_prob[ql] - q_prob[qh]
                            paper_scores[p_partner] += q_prob[qh] - q_prob[ql]
                            paper_setter_counts[p_extreme, sh] -= 1
                            paper_setter_counts[p_extreme, sl_s] += 1
                            paper_setter_counts[p_partner, sl_s] -= 1
                            paper_setter_counts[p_partner, sh] += 1
                            swapped = True
                            break
                    if swapped:
                        break
                if swapped:
                    continue
            else:
                # Pool swap on either an extreme paper or a paper holding an over-cap question
                t_idx_forced: int | None = None
                if over_cap and (it % 4 == 1):
                    for ti in topic_scan:
                        pool_ti = topic_pools[ti]
                        cap_ti = topic_caps_arr[ti]
                        if cap_ti > 0 and int(np.max(q_usage[pool_ti])) > cap_ti:
                            t_idx_forced = int(ti)
                            break
                if t_idx_forced is not None:
                    sl_s0, sl_e0 = topic_slices[t_idx_forced]
                    over_qs = topic_pools[t_idx_forced][q_usage[topic_pools[t_idx_forced]] > topic_caps_arr[t_idx_forced]]
                    target_q = int(over_qs[0])
                    holders = np.flatnonzero(np.any(paper_q[:, sl_s0:sl_e0] == target_q, axis=1))
                    p_target = int(holders[int(rng.integers(0, len(holders)))])
                    scan_topics = [t_idx_forced]
                else:
                    p_hi = int(np.argmax(paper_scores[:, a_worst]))
                    p_lo = int(np.argmin(paper_scores[:, a_worst]))
                    d_hi = np.abs(paper_scores[p_hi] - batch_mean)
                    d_lo = np.abs(paper_scores[p_lo] - batch_mean)
                    err_hi = float(np.max(d_hi) ** 2 + 0.2 * np.sum(d_hi ** 2))
                    err_lo = float(np.max(d_lo) ** 2 + 0.2 * np.sum(d_lo ** 2))
                    p_target = p_hi if err_hi >= err_lo else p_lo
                    scan_topics = [int(x) for x in topic_scan]

                d_tgt = np.abs(paper_scores[p_target] - batch_mean)
                cur_p_err = float(np.max(d_tgt) ** 2 + 0.2 * np.sum(d_tgt ** 2))
                s_p = paper_setter_counts[p_target]

                for t_idx in scan_topics:
                    sl_start, sl_end = topic_slices[t_idx]
                    pool = topic_pools[t_idx]
                    cap_t = topic_caps_arr[t_idx]
                    qs_p = paper_q[p_target, sl_start:sl_end]

                    unused_mask = ~np.isin(pool, qs_p)
                    if cap_t > 0:
                        unused_mask &= q_usage[pool] < cap_t
                    if not np.any(unused_mask):
                        continue
                    cand_q = pool[unused_mask]

                    best_gain = 1e-9
                    best_swap: tuple[int, int] | None = None

                    for rel_pos, old_q_val in enumerate(qs_p):
                        old_q = int(old_q_val)
                        old_s = int(q_setter[old_q])
                        old_u = int(q_usage[old_q])
                        s_ok = (q_setter[cand_q] == old_s) | (
                            s_p[q_setter[cand_q]] < config.max_per_setter
                        )
                        if not np.any(s_ok):
                            continue
                        valid_cands = cand_q[s_ok]
                        new_scores = paper_scores[p_target] - q_prob[old_q] + q_prob[valid_cands]
                        diffs = np.abs(new_scores - batch_mean)
                        new_errs = np.max(diffs, axis=1) ** 2 + 0.2 * np.sum(diffs ** 2, axis=1)
                        usage_bonus = 0.01 * (old_u - q_usage[valid_cands])
                        if old_u > cap_t:
                            usage_bonus += 2.0
                        gains = (cur_p_err - new_errs) + usage_bonus
                        top_idx = int(np.argmax(gains))
                        if float(gains[top_idx]) > best_gain:
                            best_gain = float(gains[top_idx])
                            best_swap = (rel_pos, int(valid_cands[top_idx]))

                    if best_swap is not None:
                        rel_pos, new_q = best_swap
                        old_q = int(qs_p[rel_pos])
                        old_s, new_s = int(q_setter[old_q]), int(q_setter[new_q])
                        paper_q[p_target, sl_start + rel_pos] = new_q
                        paper_scores[p_target] += q_prob[new_q] - q_prob[old_q]
                        q_usage[old_q] -= 1
                        q_usage[new_q] += 1
                        paper_setter_counts[p_target, old_s] -= 1
                        paper_setter_counts[p_target, new_s] += 1
                        break

        # Stage 2b: Pairwise overlap reduction if configured and exceeded
        if config.max_pairwise_overlap is not None:
            inc = np.zeros((num_papers, n_q), dtype=np.float32)
            for p_i in range(num_papers):
                inc[p_i, paper_q[p_i]] = 1.0
            ov_mat = inc @ inc.T
            np.fill_diagonal(ov_mat, 0.0)
            ov_iters = 0
            while int(np.max(ov_mat)) > config.max_pairwise_overlap and ov_iters < 500:
                ov_iters += 1
                flat_idx = int(np.argmax(ov_mat))
                p1, p2 = divmod(flat_idx, num_papers)
                shared = np.intersect1d(paper_q[p1], paper_q[p2])
                if len(shared) == 0:
                    break
                improved_ov = False
                for q_shared_val in shared:
                    q_shared = int(q_shared_val)
                    # Locate topic slice containing q_shared in p1
                    pos_in_p1 = int(np.flatnonzero(paper_q[p1] == q_shared)[0])
                    t_idx = next(
                        ti
                        for ti, (s, e) in enumerate(topic_slices)
                        if s <= pos_in_p1 < e
                    )
                    pool = topic_pools[t_idx]
                    cap_t = topic_caps_arr[t_idx]
                    old_s = int(q_setter[q_shared])
                    cand_mask = (~np.isin(pool, paper_q[p1])) & (~np.isin(pool, paper_q[p2]))
                    if cap_t > 0:
                        cand_mask &= q_usage[pool] < cap_t
                    cand_mask &= (q_setter[pool] == old_s) | (
                        paper_setter_counts[p1, q_setter[pool]] < config.max_per_setter
                    )
                    cands = pool[cand_mask]
                    if len(cands) == 0:
                        continue
                    # Pick candidate keeping p1 near target score
                    errs = np.sum(
                        (paper_scores[p1] - q_prob[q_shared] + q_prob[cands] - target_score) ** 2,
                        axis=1,
                    )
                    best_c = int(cands[int(np.argmin(errs))])
                    new_p1_score = paper_scores[p1] - q_prob[q_shared] + q_prob[best_c]
                    # Do not blow up fairness target if already met
                    temp_scores = paper_scores.copy()
                    temp_scores[p1] = new_p1_score
                    new_max_spread = float(np.max(np.max(temp_scores, axis=0) - np.min(temp_scores, axis=0)))
                    cur_max_spread = float(np.max(current_spreads()))
                    if new_max_spread > max(config.fairness_target_spread, cur_max_spread + 0.05):
                        continue

                    new_s = int(q_setter[best_c])
                    paper_q[p1, pos_in_p1] = best_c
                    paper_scores[p1] = new_p1_score
                    q_usage[q_shared] -= 1
                    q_usage[best_c] += 1
                    paper_setter_counts[p1, old_s] -= 1
                    paper_setter_counts[p1, new_s] += 1
                    inc[p1, q_shared] = 0.0
                    inc[p1, best_c] = 1.0
                    new_row = inc[p1] @ inc.T
                    new_row[p1] = 0.0
                    ov_mat[p1, :] = new_row
                    ov_mat[:, p1] = new_row
                    improved_ov = True
                    break
                if not improved_ov:
                    break

    # Convert matrix indices to ordered DB Question IDs (deterministic order inside each paper)
    paper_question_indices: list[list[int]] = []
    paper_question_ids: list[list[int]] = []
    topic_dist: Counter[str] = Counter()
    setter_dist: Counter[str] = Counter()
    diff_dist: Counter[str] = Counter()

    for p in range(num_papers):
        idxs = [int(i) for i in paper_q[p]]
        # Order questions deterministically within paper by topic order then public_id
        idxs.sort(key=lambda idx: (sorted_questions[idx].topic_id, sorted_questions[idx].public_id))
        paper_question_indices.append(idxs)
        qids = [sorted_questions[idx].id for idx in idxs]
        paper_question_ids.append(qids)
        for idx in idxs:
            q = sorted_questions[idx]
            topic_dist[q.topic_name] += 1
            setter_dist[q.setter_username] += 1
            diff_dist[q.difficulty] += 1

    # --- Stage 3: Independent Validator ---
    fairness_stats, overlap_stats = validate_batch_independently(
        questions_by_id=questions_by_id,
        paper_question_ids=paper_question_ids,
        config=config,
        effective_usage_caps=usage_caps,
    )

    overall_fairness_met = all(fs.target_met for fs in fairness_stats)
    fairness_explanation: str | None = None
    if not overall_fairness_met:
        missed = [
            f"ability {fs.ability:+g}: spread={fs.spread:.4f} > target={fs.target_spread:.4f}"
            for fs in fairness_stats
            if not fs.target_met
        ]
        fairness_explanation = (
            "Fairness target missed (" + "; ".join(missed) + "). "
            "Pool difficulty mix or hard setter/usage constraints prevented further equalization."
        )

    duration_ms = int((time.perf_counter() - start_t) * 1000)
    return BatchGenerationOutput(
        paper_question_indices=paper_question_indices,
        paper_question_ids=paper_question_ids,
        fairness_by_ability=fairness_stats,
        overall_fairness_target_met=overall_fairness_met,
        fairness_explanation=fairness_explanation,
        overlap_stats=overlap_stats,
        topic_distribution=dict(sorted(topic_dist.items())),
        setter_distribution=dict(sorted(setter_dist.items())),
        difficulty_distribution=dict(sorted(diff_dist.items())),
        duration_ms=duration_ms,
    )
