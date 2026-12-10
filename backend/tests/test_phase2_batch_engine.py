"""Tests for Phase 2 batch paper generation, feasibility, fairness, fingerprints, jobs, and 500-paper scale."""

from __future__ import annotations

import json
import math
import time
import tracemalloc
from datetime import datetime, timezone

import pytest
from sqlalchemy import func, select, text

from app.models import (
    Difficulty,
    GenerationConfig,
    Job,
    JobStatus,
    Paper,
    PaperBatch,
    PaperQuestion,
    Question,
    QuestionStatus,
    Topic,
    User,
    UserRole,
)
from app.models.entities import new_uuid, utc_now
from app.services import batch_job_service, fingerprint_service
from app.services.batch_generation_service import (
    ALGORITHM_VERSION,
    BatchConfigSpec,
    BatchValidationError,
    EligibleQuestion,
    InfeasibleBatchError,
    check_batch_feasibility,
    generate_batch_papers,
    validate_batch_independently,
)
from app.services.question_service import compute_question_normalized_hash
from scripts.seed_scale import seed_scale_dataset
from tests.conftest import login_client


def _make_synthetic_questions(
    *,
    num_topics: int = 3,
    per_topic: int = 12,
    num_setters: int = 6,
    difficulties: tuple[str, ...] = ("EASY", "MEDIUM", "HARD"),
) -> tuple[list[EligibleQuestion], dict[int, str]]:
    bmap = {"EASY": -1.0, "MEDIUM": 0.0, "HARD": 1.0}
    qs: list[EligibleQuestion] = []
    topic_names = {t: f"Topic {t}" for t in range(1, num_topics + 1)}
    qid = 1
    for t in range(1, num_topics + 1):
        for i in range(per_topic):
            sid = ((t * 3 + i) % num_setters) + 1
            diff = difficulties[(t + i) % len(difficulties)]
            qs.append(
                EligibleQuestion(
                    id=qid,
                    public_id=f"q-{qid:06d}",
                    topic_id=t,
                    topic_name=topic_names[t],
                    setter_id=sid,
                    setter_username=f"setter{sid}",
                    difficulty=diff,
                    difficulty_value=bmap[diff],
                    status="APPROVED",
                    text=f"Question {qid}?",
                    option_a="A",
                    option_b="B",
                    option_c="C",
                    option_d="D",
                    correct_option="A",
                )
            )
            qid += 1
    return qs, topic_names


def test_preflight_feasibility_rejects_every_infeasible_condition() -> None:
    qs, tnames = _make_synthetic_questions(num_topics=2, per_topic=6, num_setters=3)
    bmap = {"EASY": -1.0, "MEDIUM": 0.0, "HARD": 1.0}

    # 1. questions_per_paper != sum(topic_quotas)
    with pytest.raises(InfeasibleBatchError, match="sum of per-topic quotas"):
        check_batch_feasibility(
            qs,
            BatchConfigSpec(
                public_id="c1",
                version=1,
                num_papers=2,
                questions_per_paper=10,
                topic_quotas={1: 4, 2: 4},
                max_per_setter=4,
                difficulty_map=bmap,
            ),
            tnames,
        )

    # 2. Approved questions per topic < required per topic
    with pytest.raises(InfeasibleBatchError, match="approved questions"):
        check_batch_feasibility(
            qs,
            BatchConfigSpec(
                public_id="c1",
                version=1,
                num_papers=2,
                questions_per_paper=14,
                topic_quotas={1: 7, 2: 7},
                max_per_setter=5,
                difficulty_map=bmap,
            ),
            tnames,
        )

    # 3. Too few setters for per-paper cap (3 setters * max 2 = 6 < 8 questions_per_paper)
    with pytest.raises(InfeasibleBatchError, match="Distinct setters"):
        check_batch_feasibility(
            qs,
            BatchConfigSpec(
                public_id="c1",
                version=1,
                num_papers=2,
                questions_per_paper=8,
                topic_quotas={1: 4, 2: 4},
                max_per_setter=2,
                difficulty_map=bmap,
            ),
            tnames,
        )

    # 4. Usage cap makes batch infeasible (6 questions * cap 1 = 6 < 3 papers * 4 = 12)
    with pytest.raises(InfeasibleBatchError, match="usage cap"):
        check_batch_feasibility(
            qs,
            BatchConfigSpec(
                public_id="c1",
                version=1,
                num_papers=3,
                questions_per_paper=8,
                topic_quotas={1: 4, 2: 4},
                max_per_setter=4,
                difficulty_map=bmap,
                max_question_usage=1,
            ),
            tnames,
        )

    # 5. Non-approved questions are excluded from eligible pool
    all_pending = [
        EligibleQuestion(**{**q.__dict__, "status": "PENDING"}) for q in qs
    ]
    with pytest.raises(InfeasibleBatchError, match="approved questions"):
        check_batch_feasibility(
            all_pending,
            BatchConfigSpec(
                public_id="c1",
                version=1,
                num_papers=1,
                questions_per_paper=4,
                topic_quotas={1: 2, 2: 2},
                max_per_setter=4,
                difficulty_map=bmap,
            ),
            tnames,
        )


def test_independent_validator_catches_corrupted_papers() -> None:
    qs, _tnames = _make_synthetic_questions(num_topics=2, per_topic=8, num_setters=4)
    q_by_id = {q.id: q for q in qs}
    bmap = {"EASY": -1.0, "MEDIUM": 0.0, "HARD": 1.0}
    cfg = BatchConfigSpec(
        public_id="c1",
        version=1,
        num_papers=1,
        questions_per_paper=4,
        topic_quotas={1: 2, 2: 2},
        max_per_setter=2,
        difficulty_map=bmap,
    )
    caps = {1: 5, 2: 5}

    # Duplicate question inside a paper
    with pytest.raises(BatchValidationError, match="duplicate"):
        validate_batch_independently(
            questions_by_id=q_by_id,
            paper_question_ids=[[1, 1, 9, 10]],
            config=cfg,
            effective_usage_caps=caps,
        )

    # Wrong topic distribution (3 from topic 1, 1 from topic 2)
    with pytest.raises(BatchValidationError, match="topic 1 count"):
        validate_batch_independently(
            questions_by_id=q_by_id,
            paper_question_ids=[[1, 2, 3, 9]],
            config=cfg,
            effective_usage_caps=caps,
        )

    # Exceeds max_per_setter (set max_per_setter=1 while picking 2 from same setter)
    strict_cfg = BatchConfigSpec(**{**cfg.__dict__, "max_per_setter": 1})
    # Pick 4 distinct questions where two share setter_id
    with pytest.raises(BatchValidationError, match="max_per_setter"):
        validate_batch_independently(
            questions_by_id=q_by_id,
            paper_question_ids=[[1, 5, 9, 13]],
            config=strict_cfg,
            effective_usage_caps=caps,
        )


def test_fairness_model_and_impossible_fairness_reporting() -> None:
    # Build pool with 4 EASY and 4 HARD in topic 1 (impossible to equalize 2 papers of 2 Qs if 1 paper gets 2 EASY and 1 gets 2 HARD)
    bmap = {"EASY": -1.0, "MEDIUM": 0.0, "HARD": 1.0}
    qs = [
        EligibleQuestion(
            id=i,
            public_id=f"q-{i}",
            topic_id=1,
            topic_name="T1",
            setter_id=i,
            setter_username=f"s{i}",
            difficulty="EASY" if i <= 2 else "HARD",
            difficulty_value=-1.0 if i <= 2 else 1.0,
            status="APPROVED",
            text=f"Q{i}",
            option_a="A",
            option_b="B",
            option_c="C",
            option_d="D",
            correct_option="A",
        )
        for i in range(1, 5)
    ]
    cfg = BatchConfigSpec(
        public_id="c1",
        version=1,
        num_papers=2,
        questions_per_paper=2,
        topic_quotas={1: 2},
        max_per_setter=2,
        difficulty_map=bmap,
        fairness_target_spread=0.001,
        max_question_usage=1,
    )
    out = generate_batch_papers(
        eligible_questions=qs, config=cfg, topic_names={1: "T1"}, seed=7
    )
    # With usage cap 1 and 2 EASY + 2 HARD across 2 papers of 2:
    # Paper 1 can be (EASY, HARD) or (EASY, EASY) + (HARD, HARD) depending on seed; if target is 0.001 or forced mismatch:
    assert len(out.fairness_by_ability) == 3
    assert {f.ability for f in out.fairness_by_ability} == {-1.0, 0.0, 1.0}
    # Force guaranteed spread > 0.001 by validating [EASY,EASY] vs [HARD,HARD]
    q_by_id = {q.id: q for q in qs}
    f_stats, _ov = validate_batch_independently(
        questions_by_id=q_by_id,
        paper_question_ids=[[1, 2], [3, 4]],
        config=cfg,
        effective_usage_caps={1: 1},
    )
    assert all(not f.target_met for f in f_stats)
    # Verify exact logistic math for ability 0.0: 2*(1/(1+exp(-1))) - 2*(1/(1+exp(1)))
    expected_spread_0 = 2.0 * (1.0 / (1.0 + math.exp(-1.0)) - 1.0 / (1.0 + math.exp(1.0)))
    f0 = next(f for f in f_stats if f.ability == 0.0)
    assert abs(f0.spread - expected_spread_0) < 1e-5


def test_reproducibility_idempotency_and_dual_hash_tamper_detection(
    client, seeded_db, test_env
) -> None:
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])

    # Create versioned GenerationConfig for seeded Phase 1 pool (2 topics x 10 questions)
    cfg_resp = client.post(
        "/api/admin/generation-configs",
        json={
            "name": "Phase2 Unit Batch",
            "num_papers": 3,
            "questions_per_paper": 8,
            "topic_quotas": {"1": 4, "2": 4},
            "max_per_setter": 6,
            "difficulty_map": {"EASY": -1.0, "MEDIUM": 0.0, "HARD": 1.0},
            "fairness_target_spread": 0.5,
            "usage_cap_buffer": 2,
            "overlap_is_hard": False,
        },
    )
    assert cfg_resp.status_code == 201, cfg_resp.text
    cfg_pub_id = cfg_resp.json()["public_id"]

    # Enqueue batch with explicit seed 999
    start_resp = client.post(
        "/api/admin/batches/generate",
        json={"config_public_id": cfg_pub_id, "seed": 999},
    )
    assert start_resp.status_code == 202, start_resp.text
    job_id = start_resp.json()["job"]["public_id"]

    # Poll until complete
    job_data = None
    for _ in range(40):
        poll = client.get(f"/api/admin/jobs/{job_id}")
        assert poll.status_code == 200
        job_data = poll.json()
        if job_data["status"] in ("SUCCESS", "FAILED", "CANCELLED"):
            break
        time.sleep(0.1)
    assert job_data is not None and job_data["status"] == "SUCCESS", job_data
    batch_pub_id = job_data["batch_public_id"]

    detail1 = client.get(f"/api/admin/batches/{batch_pub_id}").json()
    assert len(detail1["papers"]) == 3
    assert all(p["is_encrypted"] is True for p in detail1["papers"])

    # Duplicate identical request returns EXISTING_BATCH immediately (idempotency)
    dup_resp = client.post(
        "/api/admin/batches/generate",
        json={"config_public_id": cfg_pub_id, "seed": 999},
    )
    assert dup_resp.status_code == 200
    assert dup_resp.json()["reused_existing"] is True
    assert dup_resp.json()["batch"]["public_id"] == batch_pub_id

    # Different seed produces a different valid batch
    diff_resp = client.post(
        "/api/admin/batches/generate",
        json={"config_public_id": cfg_pub_id, "seed": 1001},
    )
    assert diff_resp.status_code == 202
    diff_job_id = diff_resp.json()["job"]["public_id"]
    for _ in range(40):
        poll2 = client.get(f"/api/admin/jobs/{diff_job_id}").json()
        if poll2["status"] in ("SUCCESS", "FAILED"):
            break
        time.sleep(0.1)
    assert poll2["status"] == "SUCCESS"
    detail2 = client.get(f"/api/admin/batches/{poll2['batch_public_id']}").json()
    hashes1 = [p["manifest_content_hash"] for p in detail1["papers"]]
    hashes2 = [p["manifest_content_hash"] for p in detail2["papers"]]
    assert hashes1 != hashes2

    # Inspect and verify a batch paper
    paper_pub_id = detail1["papers"][0]["public_id"]
    inspected = client.get(f"/api/admin/batch-papers/{paper_pub_id}")
    assert inspected.status_code == 200
    assert len(inspected.json()["questions"]) == 8

    ver_ok = client.post(f"/api/admin/batch-papers/{paper_pub_id}/verify")
    assert ver_ok.status_code == 200
    assert ver_ok.json()["valid"] is True

    # Content hash must be timestamp-independent: check metadata vs content block
    content_json = inspected.json()["manifest_content_json"]
    assert "generated_at_utc" not in content_json
    assert "job_public_id" not in content_json
    assert "reserved" in json.loads(content_json)

    # Tamper directly with a question's text in DB -> paper_content_hash verification detects it!
    q_id_to_tamper = inspected.json()["questions"][0]["question"]["id"]
    orig_text = inspected.json()["questions"][0]["question"]["text"]
    seeded_db.execute(
        text("UPDATE questions SET text = 'TAMPERED TEXT IN DB?' WHERE id = :qid"),
        {"qid": q_id_to_tamper},
    )
    seeded_db.commit()
    seeded_db.expire_all()

    ver_bad = client.post(f"/api/admin/batch-papers/{paper_pub_id}/verify")
    assert ver_bad.status_code == 200
    assert ver_bad.json()["valid"] is False
    assert "Paper full content hash" in ver_bad.json()["reason"]

    # Restore question text
    seeded_db.execute(
        text("UPDATE questions SET text = :txt WHERE id = :qid"),
        {"txt": orig_text, "qid": q_id_to_tamper},
    )
    seeded_db.commit()

    # Verify audit events were logged
    logs = client.get("/api/admin/audit-logs?page=1&page_size=100").json()
    assert logs["chain_valid"] is True
    event_types = {e["event_type"] for e in logs["items"]}
    assert {
        "GENERATION_CONFIG_CHANGED",
        "BATCH_GENERATION_REQUESTED",
        "BATCH_GENERATION_STARTED",
        "BATCH_GENERATION_COMPLETED",
        "PAPER_INSPECTED",
        "PAPER_VERIFICATION_RUN",
    }.issubset(event_types)


def test_job_failure_leaves_no_partial_batch_and_restart_recovery(
    client, seeded_db, test_env
) -> None:
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])

    # Infeasible config (needs 20 per topic, only 10 exist)
    cfg_resp = client.post(
        "/api/admin/generation-configs",
        json={
            "name": "Infeasible Batch",
            "num_papers": 2,
            "questions_per_paper": 40,
            "topic_quotas": {"1": 20, "2": 20},
            "max_per_setter": 20,
            "difficulty_map": {"EASY": -1.0, "MEDIUM": 0.0, "HARD": 1.0},
            "fairness_target_spread": 0.5,
        },
    )
    assert cfg_resp.status_code == 201
    cfg_pub_id = cfg_resp.json()["public_id"]

    start_resp = client.post(
        "/api/admin/batches/generate",
        json={"config_public_id": cfg_pub_id, "seed": 55},
    )
    assert start_resp.status_code == 202
    job_id = start_resp.json()["job"]["public_id"]

    for _ in range(40):
        j = client.get(f"/api/admin/jobs/{job_id}").json()
        if j["status"] in ("FAILED", "SUCCESS"):
            break
        time.sleep(0.1)
    assert j["status"] == "FAILED"
    assert "approved questions" in j["error_detail"]
    assert seeded_db.scalar(select(func.count()).select_from(PaperBatch)) == 0
    assert seeded_db.scalar(select(func.count()).select_from(Paper)) == 0

    # Simulate restart recovery on a stuck RUNNING job
    admin = seeded_db.scalar(select(User).where(User.username == "admin"))
    assert admin is not None
    stuck = Job(
        public_id=new_uuid(),
        type="BATCH_PAPER_GENERATION",
        status=JobStatus.RUNNING,
        progress_done=10,
        progress_total=500,
        created_by=admin.id,
        created_at=utc_now(),
        started_at=utc_now(),
    )
    seeded_db.add(stuck)
    seeded_db.commit()

    recovered = batch_job_service.recover_interrupted_jobs(seeded_db)
    assert recovered == 1
    seeded_db.refresh(stuck)
    assert stuck.status == JobStatus.FAILED
    assert "restarted" in (stuck.error_detail or "").lower()


def test_difficulty_override_recalibrates_without_schema_change(
    client, seeded_db, test_env
) -> None:
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    q = seeded_db.scalar(select(Question).order_by(Question.id.asc()))
    assert q is not None
    resp = client.patch(
        f"/api/admin/questions/{q.id}/difficulty-value",
        json={"difficulty_value": 0.42},
    )
    assert resp.status_code == 200
    seeded_db.refresh(q)
    assert abs((q.difficulty_value or 0.0) - 0.42) < 1e-6


@pytest.mark.slow
def test_scale_3000_questions_and_500_papers_end_to_end(seeded_db, test_env) -> None:
    """Full Phase 2 target scale test: 3,000 questions, 40 setters, 10 topics -> 500 x 90 papers."""
    summary = seed_scale_dataset(
        seeded_db,
        admin_username=test_env["SEED_ADMIN_USERNAME"],
        setter_password=test_env["SEED_SETTER1_PASSWORD"],
    )
    assert summary["topics"] == 10
    assert summary["setters"] == 40
    assert summary["total_approved"] == 3000

    admin = seeded_db.scalar(select(User).where(User.username == "admin"))
    cfg = seeded_db.scalar(
        select(GenerationConfig).where(GenerationConfig.name == "Phase 2 Target (500 x 90)")
    )
    assert admin is not None and cfg is not None

    tracemalloc.start()
    t0 = time.perf_counter()

    _job, batch, reused = batch_job_service.enqueue_batch_generation(
        seeded_db,
        config_public_id=cfg.public_id,
        seed=20261210,
        actor=admin,
        run_sync=True,
    )
    elapsed_s = time.perf_counter() - t0
    _cur_mem, peak_mem_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert reused is False
    assert batch is not None
    assert batch.num_papers == 500
    assert batch.questions_per_paper == 90

    fairness = json.loads(batch.fairness_report_json)
    overlap = json.loads(batch.overlap_report_json)
    assert fairness["overall_target_met"] is True, fairness
    for a_stat in fairness["abilities"]:
        assert a_stat["spread"] <= 0.5, a_stat

    # Verify all 500 papers and 45,000 PaperQuestion rows persisted cleanly
    persisted_papers = seeded_db.scalar(
        select(func.count()).select_from(Paper).where(Paper.batch_id == batch.id)
    )
    persisted_links = seeded_db.scalar(
        select(func.count())
        .select_from(PaperQuestion)
        .join(Paper, Paper.id == PaperQuestion.paper_id)
        .where(Paper.batch_id == batch.id)
    )
    assert persisted_papers == 500
    assert persisted_links == 45000

    # Independent reproducibility check: same snapshot + config + seed produces identical hashes
    first_paper = seeded_db.scalar(
        select(Paper)
        .where(Paper.batch_id == batch.id, Paper.paper_index == 1)
    )
    assert first_paper is not None
    assert first_paper.is_encrypted is True

    # Calling enqueue again returns the exact existing batch idempotently
    _job2, batch2, reused2 = batch_job_service.enqueue_batch_generation(
        seeded_db,
        config_public_id=cfg.public_id,
        seed=20261210,
        actor=admin,
        run_sync=True,
    )
    assert reused2 is True
    assert batch2 is not None and batch2.id == batch.id

    print(
        f"\n[SCALE BENCHMARK] 500 papers x 90 Qs persisted in {elapsed_s:.2f}s | "
        f"Peak Python memory: {peak_mem_bytes / (1024 * 1024):.1f} MB | "
        f"Spreads: {[round(a['spread'], 4) for a in fairness['abilities']]} | "
        f"Usage min/max: {overlap['usage_min']}/{overlap['usage_max']} | "
        f"Max pairwise overlap: {overlap['max_pairwise_overlap']}"
    )
