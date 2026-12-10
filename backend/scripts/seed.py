"""Idempotent database seed script.

Creates:
- 5 unified Admin/Trustee accounts (1 primary + 4 custodian peers, credentials from env)
- 2 Setter accounts (credentials from env)
- 2 lookup topics + 2 sample exam centres
- 20 APPROVED questions (10 per topic, 10 per setter, mixed difficulties)
- 3-of-5 Shamir Master Key ceremony across the 5 Admin custodians (plaintext shares
  are never stored in the database; written once locally to gitignored .custodian_shares.json)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

# Allow running directly as `python scripts/seed.py` from `backend/`
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.auth import hash_password
from app.core.config import SeedSettings, get_seed_settings
from app.core.db import get_session_factory
from app.models import (
    Difficulty,
    ExamCentre,
    MasterKeyConfig,
    Question,
    QuestionStatus,
    Topic,
    User,
    UserRole,
)
from app.models.entities import new_uuid, utc_now
from app.services.key_release_service import initialize_master_key_ceremony
from app.services.question_service import (
    compute_question_normalized_hash,
    normalize_topic_name,
)

TOPIC_NETWORK = "Network Security"
TOPIC_CRYPTO = "Cryptography & Authentication"

SEED_QUESTIONS: list[dict[str, object]] = [
    # --- Topic 1: Network Security (5 by setter1, 5 by setter2) ---
    {
        "setter_key": "setter1",
        "topic": TOPIC_NETWORK,
        "difficulty": Difficulty.EASY,
        "text": "Which OSI layer is primarily responsible for logical addressing and packet routing across networks?",
        "option_a": "Data Link Layer",
        "option_b": "Network Layer",
        "option_c": "Transport Layer",
        "option_d": "Session Layer",
        "correct_option": "B",
    },
    {
        "setter_key": "setter1",
        "topic": TOPIC_NETWORK,
        "difficulty": Difficulty.EASY,
        "text": "What is the default destination port used by HTTPS traffic over TLS?",
        "option_a": "80",
        "option_b": "22",
        "option_c": "443",
        "option_d": "8443",
        "correct_option": "C",
    },
    {
        "setter_key": "setter1",
        "topic": TOPIC_NETWORK,
        "difficulty": Difficulty.MEDIUM,
        "text": "Which TCP mechanism helps mitigate SYN flood resource exhaustion on a listening server?",
        "option_a": "SYN cookies",
        "option_b": "ARP spoofing",
        "option_c": "Split horizon",
        "option_d": "ICMP redirect",
        "correct_option": "A",
    },
    {
        "setter_key": "setter1",
        "topic": TOPIC_NETWORK,
        "difficulty": Difficulty.MEDIUM,
        "text": "What security property does DNSSEC provide for DNS responses?",
        "option_a": "Payload confidentiality via AES",
        "option_b": "Origin authentication and data integrity",
        "option_c": "Anonymous recursive resolution",
        "option_d": "Automatic IPsec tunnel negotiation",
        "correct_option": "B",
    },
    {
        "setter_key": "setter1",
        "topic": TOPIC_NETWORK,
        "difficulty": Difficulty.HARD,
        "text": "Which BGP security extension cryptographically verifies that an AS is authorized to originate an IP prefix?",
        "option_a": "BGP Route Origin Authorization via RPKI",
        "option_b": "Reverse Path Filtering",
        "option_c": "Port Security Sticky MAC",
        "option_d": "Private VLAN Isolation",
        "correct_option": "A",
    },
    {
        "setter_key": "setter2",
        "topic": TOPIC_NETWORK,
        "difficulty": Difficulty.EASY,
        "text": "Which protocol resolves an IPv4 address to a local Ethernet MAC address?",
        "option_a": "DHCP",
        "option_b": "DNS",
        "option_c": "ARP",
        "option_d": "ICMP",
        "correct_option": "C",
    },
    {
        "setter_key": "setter2",
        "topic": TOPIC_NETWORK,
        "difficulty": Difficulty.MEDIUM,
        "text": "Why is a stateful firewall more resistant to unsolicited ACK scans than a stateless packet filter?",
        "option_a": "It encrypts all packet headers",
        "option_b": "It tracks active connection state in a session table",
        "option_c": "It blocks all UDP datagrams by default",
        "option_d": "It replaces TCP sequence numbers",
        "correct_option": "B",
    },
    {
        "setter_key": "setter2",
        "topic": TOPIC_NETWORK,
        "difficulty": Difficulty.MEDIUM,
        "text": "In IEEE 802.1X network access control, which component acts as the authenticator?",
        "option_a": "The end-user supplicant workstation",
        "option_b": "The network switch or wireless access point",
        "option_c": "The external DNS resolver",
        "option_d": "The browser certificate store",
        "correct_option": "B",
    },
    {
        "setter_key": "setter2",
        "topic": TOPIC_NETWORK,
        "difficulty": Difficulty.HARD,
        "text": "In IPsec, which mode encapsulates the entire original IP packet inside a new IP header for gateway-to-gateway VPNs?",
        "option_a": "Transport mode",
        "option_b": "Tunnel mode",
        "option_c": "Opportunistic mode",
        "option_d": "Passthrough mode",
        "correct_option": "B",
    },
    {
        "setter_key": "setter2",
        "topic": TOPIC_NETWORK,
        "difficulty": Difficulty.HARD,
        "text": "Which TLS 1.3 design change eliminated RSA static key transport to guarantee forward secrecy?",
        "option_a": "Requiring ephemeral Diffie-Hellman key exchange",
        "option_b": "Switching all records to CBC padding",
        "option_c": "Removing certificate chains from ServerHello",
        "option_d": "Replacing SHA-256 with MD5",
        "correct_option": "A",
    },
    # --- Topic 2: Cryptography & Authentication (5 by setter1, 5 by setter2) ---
    {
        "setter_key": "setter1",
        "topic": TOPIC_CRYPTO,
        "difficulty": Difficulty.EASY,
        "text": "Which property of a cryptographic hash function ensures it is infeasible to find two distinct inputs with the same digest?",
        "option_a": "Key escrow",
        "option_b": "Collision resistance",
        "option_c": "Cipher chaining",
        "option_d": "Padding oracle resistance",
        "correct_option": "B",
    },
    {
        "setter_key": "setter1",
        "topic": TOPIC_CRYPTO,
        "difficulty": Difficulty.EASY,
        "text": "Why must a unique random salt be stored alongside each password hash?",
        "option_a": "To compress the password before hashing",
        "option_b": "To defeat precomputed rainbow tables and identical-password detection",
        "option_c": "To allow administrators to decrypt user passwords",
        "option_d": "To shorten the output digest length",
        "correct_option": "B",
    },
    {
        "setter_key": "setter1",
        "topic": TOPIC_CRYPTO,
        "difficulty": Difficulty.MEDIUM,
        "text": "Which authenticated encryption mode provides both confidentiality and integrity protection with a single key?",
        "option_a": "AES-ECB",
        "option_b": "AES-CBC without MAC",
        "option_c": "AES-GCM",
        "option_d": "3DES-OFB",
        "correct_option": "C",
    },
    {
        "setter_key": "setter1",
        "topic": TOPIC_CRYPTO,
        "difficulty": Difficulty.MEDIUM,
        "text": "What catastrophic failure occurs if an AES-GCM nonce is reused with the same encryption key?",
        "option_a": "XOR of plaintexts is exposed and GHASH authentication key recovery becomes possible",
        "option_b": "The key size automatically degrades to 64 bits",
        "option_c": "The ciphertext doubles in length",
        "option_d": "The receiver switches to RSA decryption",
        "correct_option": "A",
    },
    {
        "setter_key": "setter1",
        "topic": TOPIC_CRYPTO,
        "difficulty": Difficulty.HARD,
        "text": "In a (k, n) Shamir Secret Sharing scheme, how much information about the secret do k minus 1 shares reveal?",
        "option_a": "Half of the secret bits",
        "option_b": "Zero information in the information-theoretic sense",
        "option_c": "Only the least significant byte",
        "option_d": "The SHA-256 hash of the secret",
        "correct_option": "B",
    },
    {
        "setter_key": "setter2",
        "topic": TOPIC_CRYPTO,
        "difficulty": Difficulty.EASY,
        "text": "Which HTTP cookie attribute prevents client-side JavaScript from reading an authentication token via document.cookie?",
        "option_a": "HttpOnly",
        "option_b": "Max-Age",
        "option_c": "Domain",
        "option_d": "Partitioned",
        "correct_option": "A",
    },
    {
        "setter_key": "setter2",
        "topic": TOPIC_CRYPTO,
        "difficulty": Difficulty.MEDIUM,
        "text": "Why is Argon2id preferred over raw SHA-256 for storing user passwords?",
        "option_a": "Argon2id is memory-hard and configurable in time and memory cost",
        "option_b": "SHA-256 cannot hash strings longer than 16 bytes",
        "option_c": "Argon2id produces reversible encrypted passwords",
        "option_d": "SHA-256 is not deterministic",
        "correct_option": "A",
    },
    {
        "setter_key": "setter2",
        "topic": TOPIC_CRYPTO,
        "difficulty": Difficulty.MEDIUM,
        "text": "In envelope encryption, what is the role of the Key Encryption Key (KEK)?",
        "option_a": "It directly encrypts large binary files in chunks",
        "option_b": "It wraps and protects the per-object Data Encryption Key (DEK)",
        "option_c": "It replaces the need for TLS transport",
        "option_d": "It acts as a public signature verification key",
        "correct_option": "B",
    },
    {
        "setter_key": "setter2",
        "topic": TOPIC_CRYPTO,
        "difficulty": Difficulty.HARD,
        "text": "Why should a JWT verification routine explicitly restrict accepted signature algorithms?",
        "option_a": "To prevent algorithm confusion attacks such as none or HS256 with an RSA public key",
        "option_b": "To allow unsigned tokens in development environments",
        "option_c": "To reduce the base64url header size",
        "option_d": "To bypass expiration claim validation",
        "correct_option": "A",
    },
    {
        "setter_key": "setter2",
        "topic": TOPIC_CRYPTO,
        "difficulty": Difficulty.HARD,
        "text": "Which construction binds a secret key to a message hash without susceptibility to length-extension attacks?",
        "option_a": "H(key || message)",
        "option_b": "HMAC",
        "option_c": "CRC32",
        "option_d": "Base64(key + message)",
        "correct_option": "B",
    },
]


def _get_or_create_user(
    db: Session,
    *,
    username: str,
    password: str,
    role: UserRole,
) -> User:
    existing = db.scalar(select(User).where(User.username == username))
    if existing is not None:
        return existing
    user = User(
        username=username,
        password_hash=hash_password(password),
        role=role,
        is_active=True,
        created_at=utc_now(),
    )
    db.add(user)
    db.flush()
    return user


def _get_or_create_topic(db: Session, name: str, actor_id: int) -> Topic:
    cleaned, normalized = normalize_topic_name(name)
    existing = db.scalar(select(Topic).where(Topic.normalized_name == normalized))
    if existing is not None:
        return existing
    topic = Topic(
        name=cleaned,
        normalized_name=normalized,
        is_active=True,
        created_by=actor_id,
        created_at=utc_now(),
    )
    db.add(topic)
    db.flush()
    return topic


def _get_or_create_centre(
    db: Session,
    *,
    centre_code: str,
    name: str,
    address: str,
    city: str,
    state: str,
    country: str,
    postal_code: str,
    contact_person: str,
    contact_email: str,
    contact_phone: str,
    actor_id: int,
) -> ExamCentre:
    existing = db.scalar(
        select(ExamCentre).where(ExamCentre.centre_code == centre_code)
    )
    if existing is not None:
        return existing
    now = utc_now()
    centre = ExamCentre(
        public_id=new_uuid(),
        centre_code=centre_code,
        name=name,
        address=address,
        city=city,
        state=state,
        country=country,
        postal_code=postal_code,
        contact_person=contact_person,
        contact_email=contact_email,
        contact_phone=contact_phone,
        is_active=True,
        created_at=now,
        updated_at=now,
        created_by=actor_id,
        updated_by=actor_id,
    )
    db.add(centre)
    db.flush()
    return centre


def seed_database(
    db: Session,
    seed_settings: SeedSettings,
    *,
    custodian_shares_output_path: Path | None = None,
) -> dict[str, object]:
    """Idempotently populate admins, setters, topics, centres, questions, and Shamir 3-of-5 ceremony."""
    primary_admin = _get_or_create_user(
        db,
        username=seed_settings.admin_username,
        password=seed_settings.admin_password,
        role=UserRole.ADMIN,
    )
    admin_custodians: list[User] = [primary_admin]
    for uname, upass in seed_settings.extra_admins:
        admin_custodians.append(
            _get_or_create_user(
                db,
                username=uname,
                password=upass,
                role=UserRole.ADMIN,
            )
        )

    setter1 = _get_or_create_user(
        db,
        username=seed_settings.setter1_username,
        password=seed_settings.setter1_password,
        role=UserRole.SETTER,
    )
    setter2 = _get_or_create_user(
        db,
        username=seed_settings.setter2_username,
        password=seed_settings.setter2_password,
        role=UserRole.SETTER,
    )

    topic_map = {
        TOPIC_NETWORK: _get_or_create_topic(db, TOPIC_NETWORK, primary_admin.id),
        TOPIC_CRYPTO: _get_or_create_topic(db, TOPIC_CRYPTO, primary_admin.id),
    }
    setter_map = {"setter1": setter1, "setter2": setter2}

    _get_or_create_centre(
        db,
        centre_code="CTR-NORTH",
        name="North Zone Exam Centre",
        address="100 Hebbal Outer Ring Road",
        city="Bengaluru",
        state="Karnataka",
        country="India",
        postal_code="560024",
        contact_person="North Coordinator",
        contact_email="ctr-north@exam-centre.example",
        contact_phone="+918023456701",
        actor_id=primary_admin.id,
    )
    _get_or_create_centre(
        db,
        centre_code="CTR-SOUTH",
        name="South Zone Exam Centre",
        address="200 Electronic City Phase 1",
        city="Bengaluru",
        state="Karnataka",
        country="India",
        postal_code="560100",
        contact_person="South Coordinator",
        contact_email="ctr-south@exam-centre.example",
        contact_phone="+918023456702",
        actor_id=primary_admin.id,
    )

    created_questions = 0
    now = utc_now()
    for item in SEED_QUESTIONS:
        text = str(item["text"])
        option_a = str(item["option_a"])
        option_b = str(item["option_b"])
        option_c = str(item["option_c"])
        option_d = str(item["option_d"])
        norm_hash = compute_question_normalized_hash(
            text=text,
            option_a=option_a,
            option_b=option_b,
            option_c=option_c,
            option_d=option_d,
        )
        existing_q = db.scalar(
            select(Question).where(Question.normalized_hash == norm_hash)
        )
        if existing_q is not None:
            continue

        setter = setter_map[str(item["setter_key"])]
        topic = topic_map[str(item["topic"])]
        question = Question(
            public_id=new_uuid(),
            setter_id=setter.id,
            topic_id=topic.id,
            difficulty=item["difficulty"],  # type: ignore[arg-type]
            text=text,
            option_a=option_a,
            option_b=option_b,
            option_c=option_c,
            option_d=option_d,
            correct_option=str(item["correct_option"]),
            status=QuestionStatus.APPROVED,
            normalized_hash=norm_hash,
            reviewed_by=primary_admin.id,
            reviewed_at=now,
            rejection_reason=None,
            created_at=now,
            updated_at=now,
        )
        db.add(question)
        created_questions += 1

    db.commit()

    issued_shares: dict[str, str] = {}
    ceremony_exists = db.scalar(select(MasterKeyConfig.id).limit(1)) is not None
    if not ceremony_exists and len(admin_custodians) == 5:
        issued_shares = initialize_master_key_ceremony(
            db,
            custodian_admins=admin_custodians,
            actor=primary_admin,
        )
        if custodian_shares_output_path is not None:
            custodian_shares_output_path.write_text(
                json.dumps(issued_shares, indent=2),
                encoding="utf-8",
            )

    return {
        "topics": len(topic_map),
        "users": len(admin_custodians) + 2,
        "questions_created": created_questions,
        "total_seed_questions": len(SEED_QUESTIONS),
        "ceremony_initialized": bool(issued_shares) or ceremony_exists,
        "issued_shares": issued_shares,
    }


def main() -> None:
    seed_settings = get_seed_settings()
    session_factory = get_session_factory()
    shares_path = BACKEND_DIR.parent / ".custodian_shares.json"
    with session_factory() as db:
        summary = seed_database(
            db,
            seed_settings,
            custodian_shares_output_path=shares_path,
        )
    print(
        "Seed complete: "
        f"topics={summary['topics']}, users={summary['users']}, "
        f"questions_created={summary['questions_created']}, "
        f"ceremony_initialized={summary['ceremony_initialized']}"
    )


if __name__ == "__main__":
    main()
