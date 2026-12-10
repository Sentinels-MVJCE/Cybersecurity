"""Synthetic Phase 2 scale seeder: 3,000 APPROVED questions (40 setters x 75, 10 topics x 300).

Also provisions a default active GenerationConfig (500 papers, 90 questions/paper,
9 per topic, max 6 per setter, fairness spread target <= 0.5).
"""

from __future__ import annotations

import sys
from pathlib import Path

from sqlalchemy import insert, select
from sqlalchemy.orm import Session

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.auth import hash_password
from app.core.config import get_seed_settings
from app.core.db import get_session_factory
from app.models import (
    Difficulty,
    GenerationConfig,
    Question,
    QuestionStatus,
    Topic,
    User,
    UserRole,
)
from app.models.entities import new_uuid, utc_now
from app.services.batch_generation_service import DEFAULT_DIFFICULTY_MAP
from app.services.fingerprint_service import canonical_json
from app.services.question_service import (
    compute_question_normalized_hash,
    normalize_topic_name,
)

SCALE_TOPIC_NAMES: tuple[str, ...] = (
    "Network Security",
    "Cryptography & Authentication",
    "Web Application Security",
    "Operating Systems & Kernel Hardening",
    "Cloud & Container Security",
    "Identity & Access Management",
    "Incident Response & Forensics",
    "Malware Analysis & Reverse Engineering",
    "Secure Software Engineering",
    "Governance, Risk & Compliance",
)


def seed_scale_dataset(
    db: Session,
    *,
    admin_username: str,
    setter_password: str,
    questions_per_topic: int = 300,
    num_setters: int = 40,
) -> dict[str, object]:
    """Idempotently ensure 10 topics, 40 setters, 3,000 APPROVED questions, and target GenerationConfig."""
    admin = db.scalar(select(User).where(User.username == admin_username))
    if admin is None:
        raise RuntimeError(
            f"Primary admin '{admin_username}' not found. Run scripts/seed.py first."
        )

    now = utc_now()

    # 1. Ensure 10 active topics
    topics: list[Topic] = []
    for name in SCALE_TOPIC_NAMES:
        cleaned, norm = normalize_topic_name(name)
        topic = db.scalar(select(Topic).where(Topic.normalized_name == norm))
        if topic is None:
            topic = Topic(
                name=cleaned,
                normalized_name=norm,
                is_active=True,
                created_by=admin.id,
                created_at=now,
            )
            db.add(topic)
            db.flush()
        topics.append(topic)

    # 2. Ensure 40 setters (reusing existing setters or adding scale_setter_XX)
    setters = list(
        db.scalars(
            select(User).where(User.role == UserRole.SETTER).order_by(User.id.asc())
        ).all()
    )
    existing_usernames = {u.username for u in setters}
    shared_hash = hash_password(setter_password)
    idx = 1
    while len(setters) < num_setters:
        uname = f"scale_setter_{idx:02d}"
        idx += 1
        if uname in existing_usernames:
            continue
        user = User(
            username=uname,
            password_hash=shared_hash,
            role=UserRole.SETTER,
            is_active=True,
            created_at=now,
        )
        db.add(user)
        db.flush()
        setters.append(user)
        existing_usernames.add(uname)

    setters = setters[:num_setters]

    # 3. Count existing approved questions per topic & per setter
    existing_hashes = set(db.scalars(select(Question.normalized_hash)).all())
    topic_counts: dict[int, int] = {t.id: 0 for t in topics}
    setter_counts: dict[int, int] = {s.id: 0 for s in setters}
    for row in db.execute(
        select(Question.topic_id, Question.setter_id).where(
            Question.status == QuestionStatus.APPROVED
        )
    ).all():
        if row.topic_id in topic_counts:
            topic_counts[row.topic_id] += 1
        if row.setter_id in setter_counts:
            setter_counts[row.setter_id] += 1

    target_per_setter = (len(topics) * questions_per_topic) // num_setters
    difficulties = (Difficulty.EASY, Difficulty.MEDIUM, Difficulty.HARD)

    to_insert: list[dict[str, object]] = []
    seq = 1
    for t_idx, topic in enumerate(topics):
        needed_t = max(0, questions_per_topic - topic_counts[topic.id])
        for i in range(needed_t):
            # Pick setter with fewest questions so every setter reaches exactly 75
            setter = min(setters, key=lambda s: (setter_counts[s.id], s.id))
            diff = difficulties[(t_idx + i) % 3]
            while True:
                q_text = (
                    f"[Scale-{topic.id}-{seq:05d}] Evaluate security control #{seq} "
                    f"for {topic.name} under {diff.value} threat conditions?"
                )
                opt_a = f"Validated control measure {seq}-A"
                opt_b = f"Legacy fallback mechanism {seq}-B"
                opt_c = f"Unauthenticated bypass path {seq}-C"
                opt_d = f"Disabled audit telemetry {seq}-D"
                seq += 1
                norm_hash = compute_question_normalized_hash(
                    text=q_text,
                    option_a=opt_a,
                    option_b=opt_b,
                    option_c=opt_c,
                    option_d=opt_d,
                )
                if norm_hash not in existing_hashes:
                    existing_hashes.add(norm_hash)
                    break

            setter_counts[setter.id] += 1
            topic_counts[topic.id] += 1
            to_insert.append(
                {
                    "public_id": new_uuid(),
                    "setter_id": setter.id,
                    "topic_id": topic.id,
                    "difficulty": diff,
                    "difficulty_value": None,
                    "text": q_text,
                    "option_a": opt_a,
                    "option_b": opt_b,
                    "option_c": opt_c,
                    "option_d": opt_d,
                    "correct_option": "A",
                    "status": QuestionStatus.APPROVED,
                    "normalized_hash": norm_hash,
                    "reviewed_by": admin.id,
                    "reviewed_at": now,
                    "rejection_reason": None,
                    "created_at": now,
                    "updated_at": now,
                }
            )

    if to_insert:
        db.execute(insert(Question), to_insert)

    # 4. Ensure default Phase 2 Target GenerationConfig exists
    cfg_name = "Phase 2 Target (500 x 90)"
    existing_cfg = db.scalar(
        select(GenerationConfig).where(GenerationConfig.name == cfg_name)
    )
    if existing_cfg is None:
        quotas = {str(t.id): 9 for t in topics}
        cfg = GenerationConfig(
            public_id=new_uuid(),
            name=cfg_name,
            version=1,
            is_active=True,
            num_papers=500,
            questions_per_paper=90,
            topic_quotas_json=canonical_json(quotas),
            max_per_setter=6,
            difficulty_map_json=canonical_json(DEFAULT_DIFFICULTY_MAP),
            fairness_target_spread=0.5,
            max_question_usage=None,
            usage_cap_buffer=2,
            max_pairwise_overlap=None,
            overlap_is_hard=False,
            created_by=admin.id,
            created_at=now,
        )
        db.add(cfg)

    db.commit()
    return {
        "topics": len(topics),
        "setters": len(setters),
        "questions_inserted": len(to_insert),
        "target_per_setter": target_per_setter,
        "total_approved": sum(topic_counts.values()),
    }


def main() -> None:
    seed_settings = get_seed_settings()
    session_factory = get_session_factory()
    with session_factory() as db:
        summary = seed_scale_dataset(
            db,
            admin_username=seed_settings.admin_username,
            setter_password=seed_settings.setter1_password,
        )
    print(f"Scale seed complete: {summary}")


if __name__ == "__main__":
    main()
