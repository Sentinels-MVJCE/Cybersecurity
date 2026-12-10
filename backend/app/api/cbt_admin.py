"""Administrator routes for Phase 3D CBT roster, live monitoring, backups, answer-key unlock, and sync."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.api.serializers import handle_service_error
from app.core.db import get_db
from app.core.permissions import require_admin, require_key_custodian
from app.models import AnswerKeyPackage, KeyCustodian, SyncBundleRecord, User
from app.schemas.cbt import (
    AnswerKeyCandidateScoreOut,
    AnswerKeyProvisionRequest,
    AnswerKeyShareRequest,
    AnswerKeyStatusOut,
    BackupTriggerRequest,
    CandidateMonitorOut,
    CandidateTimeExtensionRequest,
    CandidateVariantAuditOut,
    EncryptedAnswerBackupOut,
    ImportedAuditLogOut,
    RosterProvisionRequest,
    SyncBundleOut,
    SyncConflictOut,
    SyncExportRequest,
    SyncImportRequest,
)
from app.services import answer_key_service, backup_sync_service, cbt_service
from app.services.exceptions import ServiceError

router = APIRouter(
    prefix="/api/admin/cbt",
    tags=["admin-cbt"],
    dependencies=[Depends(require_admin)],
)


def _to_answer_key_out(ak: AnswerKeyPackage) -> AnswerKeyStatusOut:
    scores_raw = json.loads(ak.score_summary_json) if ak.score_summary_json else None
    return AnswerKeyStatusOut(
        public_id=ak.public_id,
        assignment_public_id=ak.assignment.public_id,
        package_public_id=ak.package.public_id,
        package_version=ak.package_version,
        status=ak.status,
        required_threshold=ak.required_threshold,
        approvals_collected=len(ak.approvals),
        approved_by_slots=[
            {
                "username": app.user.username,
                "share_index": app.share_index,
                "approved_at": app.approved_at.isoformat(),
            }
            for app in ak.approvals
        ],
        signing_key_id=ak.signing_key_id,
        recipient_key_ref=ak.recipient_key_ref,
        key_sha256=ak.key_sha256,
        authorized_at=ak.authorized_at,
        decrypted_at=ak.decrypted_at,
        scores=[AnswerKeyCandidateScoreOut(**s) for s in scores_raw] if scores_raw is not None else None,
        created_at=ak.created_at,
    )


@router.post("/roster", response_model=list[CandidateMonitorOut], status_code=status.HTTP_201_CREATED)
def provision_roster(
    payload: RosterProvisionRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[CandidateMonitorOut]:
    try:
        cands = cbt_service.provision_candidates(
            db,
            assignment_public_id=payload.assignment_public_id,
            centre_public_id=payload.centre_public_id,
            items=payload.candidates,
            actor=current_admin,
        )
        return [
            CandidateMonitorOut(
                public_id=c.public_id,
                assignment_public_id=payload.assignment_public_id,
                centre_code=c.centre.centre_code,
                roll_number=c.roll_number,
                full_name=c.full_name,
                seat_label=c.seat_label,
                status=c.status,
                has_variant=False,
                started_at=c.started_at,
                deadline_at=c.deadline_at,
                submitted_at=c.submitted_at,
                last_seen_at=c.last_seen_at,
                save_count=c.save_count,
                answered_count=0,
                anomaly_count=c.anomaly_count,
                time_extension_minutes=c.time_extension_minutes,
                time_extension_reason=c.time_extension_reason,
            )
            for c in cands
        ]
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/assignments/{assignment_public_id}/candidates", response_model=list[CandidateMonitorOut])
def monitor_assignment_candidates(
    assignment_public_id: str,
    db: Session = Depends(get_db),
) -> list[CandidateMonitorOut]:
    try:
        rows = cbt_service.list_candidates_for_monitoring(
            db, assignment_public_id=assignment_public_id
        )
        return [
            CandidateMonitorOut(
                public_id=c.public_id,
                assignment_public_id=assignment_public_id,
                centre_code=c.centre.centre_code,
                roll_number=c.roll_number,
                full_name=c.full_name,
                seat_label=c.seat_label,
                status=c.status,
                has_variant=has_var,
                started_at=c.started_at,
                deadline_at=c.deadline_at,
                submitted_at=c.submitted_at,
                last_seen_at=c.last_seen_at,
                save_count=c.save_count,
                answered_count=ans_cnt,
                anomaly_count=c.anomaly_count,
                time_extension_minutes=c.time_extension_minutes,
                time_extension_reason=c.time_extension_reason,
            )
            for c, ans_cnt, has_var in rows
        ]
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/candidates/{candidate_public_id}/extend-time", response_model=CandidateMonitorOut)
def extend_candidate_deadline(
    candidate_public_id: str,
    payload: CandidateTimeExtensionRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> CandidateMonitorOut:
    try:
        c = cbt_service.extend_candidate_time(
            db,
            candidate_public_id=candidate_public_id,
            extra_minutes=payload.extra_minutes,
            reason=payload.reason,
            actor=current_admin,
        )
        return CandidateMonitorOut(
            public_id=c.public_id,
            assignment_public_id=c.assignment.public_id,
            centre_code=c.centre.centre_code,
            roll_number=c.roll_number,
            full_name=c.full_name,
            seat_label=c.seat_label,
            status=c.status,
            has_variant=c.variant is not None,
            started_at=c.started_at,
            deadline_at=c.deadline_at,
            submitted_at=c.submitted_at,
            last_seen_at=c.last_seen_at,
            save_count=c.save_count,
            answered_count=0,
            anomaly_count=c.anomaly_count,
            time_extension_minutes=c.time_extension_minutes,
            time_extension_reason=c.time_extension_reason,
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/candidates/{candidate_public_id}/variant-mapping", response_model=CandidateVariantAuditOut)
def get_candidate_variant_mapping(
    candidate_public_id: str,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> CandidateVariantAuditOut:
    try:
        cand, var = cbt_service.get_variant_mapping_for_audit(
            db, candidate_public_id=candidate_public_id, actor=current_admin
        )
        return CandidateVariantAuditOut(
            candidate_public_id=cand.public_id,
            assignment_public_id=cand.assignment.public_id,
            roll_number=cand.roll_number,
            question_order=json.loads(var.question_order_json),
            option_orders=json.loads(var.option_orders_json),
            variant_fingerprint_sha256=var.variant_fingerprint_sha256,
            investigative_notice=cbt_service.INVESTIGATIVE_CAVEAT,
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/backups", response_model=EncryptedAnswerBackupOut, status_code=status.HTTP_201_CREATED)
def trigger_encrypted_backup(
    payload: BackupTriggerRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> EncryptedAnswerBackupOut:
    try:
        assignment = cbt_service._load_assignment_for_cbt(
            db, assignment_public_id=payload.assignment_public_id
        )
        b = backup_sync_service.create_encrypted_backup(
            db,
            assignment_id=assignment.id,
            trigger_reason="MANUAL",
            created_by_label=current_admin.username,
            commit=True,
        )
        return EncryptedAnswerBackupOut(
            public_id=b.public_id,
            assignment_public_id=payload.assignment_public_id,
            centre_code=assignment.centre.centre_code,
            trigger_reason=b.trigger_reason,
            candidate_count=b.candidate_count,
            storage_path=b.storage_path,
            ciphertext_sha256=b.ciphertext_sha256,
            wrapped_key_ref=b.wrapped_key_ref,
            created_by_label=b.created_by_label,
            created_at=b.created_at,
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/backups/{assignment_public_id}", response_model=list[EncryptedAnswerBackupOut])
def list_assignment_backups(
    assignment_public_id: str,
    db: Session = Depends(get_db),
) -> list[EncryptedAnswerBackupOut]:
    try:
        rows = backup_sync_service.list_backups_for_assignment(
            db, assignment_public_id=assignment_public_id
        )
        return [
            EncryptedAnswerBackupOut(
                public_id=b.public_id,
                assignment_public_id=assignment_public_id,
                centre_code=b.centre.centre_code,
                trigger_reason=b.trigger_reason,
                candidate_count=b.candidate_count,
                storage_path=b.storage_path,
                ciphertext_sha256=b.ciphertext_sha256,
                wrapped_key_ref=b.wrapped_key_ref,
                created_by_label=b.created_by_label,
                created_at=b.created_at,
            )
            for b in rows
        ]
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/answer-key/provision", response_model=AnswerKeyStatusOut, status_code=status.HTTP_201_CREATED)
def provision_answer_key(
    payload: AnswerKeyProvisionRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AnswerKeyStatusOut:
    try:
        ak, _reused = answer_key_service.provision_sealed_answer_key(
            db, assignment_public_id=payload.assignment_public_id, actor=current_admin
        )
        return _to_answer_key_out(ak)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/answer-key/{assignment_public_id}", response_model=AnswerKeyStatusOut)
def get_answer_key_status(
    assignment_public_id: str,
    db: Session = Depends(get_db),
) -> AnswerKeyStatusOut:
    try:
        ak = answer_key_service.get_answer_key_for_assignment(
            db, assignment_public_id=assignment_public_id
        )
        return _to_answer_key_out(ak)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/answer-key/{assignment_public_id}/shares", response_model=AnswerKeyStatusOut)
def submit_answer_key_share(
    assignment_public_id: str,
    payload: AnswerKeyShareRequest,
    custodian_ctx: tuple[User, KeyCustodian] = Depends(require_key_custodian),
    db: Session = Depends(get_db),
) -> AnswerKeyStatusOut:
    custodian_user, custodian = custodian_ctx
    try:
        ak = answer_key_service.submit_answer_key_custodian_share(
            db,
            assignment_public_id=assignment_public_id,
            custodian_user=custodian_user,
            custodian=custodian,
            share_token=payload.share,
        )
        return _to_answer_key_out(ak)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/answer-key/{assignment_public_id}/unlock", response_model=AnswerKeyStatusOut)
def unlock_and_score_answer_key(
    assignment_public_id: str,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AnswerKeyStatusOut:
    try:
        ak = answer_key_service.unlock_and_score_answer_key(
            db, assignment_public_id=assignment_public_id, actor=current_admin
        )
        return _to_answer_key_out(ak)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


def _to_sync_bundle_out(
    rec: SyncBundleRecord, *, replayed_existing: bool = False
) -> SyncBundleOut:
    return SyncBundleOut(
        public_id=rec.public_id,
        bundle_uuid=rec.bundle_uuid,
        assignment_public_id=rec.assignment.public_id,
        centre_code=rec.centre.centre_code,
        direction=rec.direction,
        bundle_sha256=rec.bundle_sha256,
        signing_key_id=rec.signing_key_id,
        record_counts=json.loads(rec.record_counts_json),
        storage_path=rec.storage_path,
        status=rec.status,
        actor_username=rec.actor_username,
        source_created_at=rec.source_created_at,
        conflicts_count=rec.conflicts_count,
        imported_audit_count=rec.imported_audit_count,
        created_at=rec.created_at,
        replayed_existing=replayed_existing,
    )


@router.post("/sync/export", response_model=SyncBundleOut, status_code=status.HTTP_201_CREATED)
def export_post_exam_sync(
    payload: SyncExportRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> SyncBundleOut:
    try:
        rec = backup_sync_service.export_sync_bundle(
            db, assignment_public_id=payload.assignment_public_id, actor=current_admin
        )
        return _to_sync_bundle_out(rec)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/sync/import", response_model=SyncBundleOut)
def import_post_exam_sync(
    payload: SyncImportRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> SyncBundleOut:
    try:
        rec, replayed = backup_sync_service.import_sync_bundle(
            db,
            assignment_public_id=payload.assignment_public_id,
            storage_path=payload.storage_path,
            bundle_bytes=payload.bundle_json.encode("utf-8") if payload.bundle_json else None,
            actor=current_admin,
        )
        return _to_sync_bundle_out(rec, replayed_existing=replayed)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/sync/{assignment_public_id}", response_model=list[SyncBundleOut])
def list_assignment_sync_bundles(
    assignment_public_id: str,
    db: Session = Depends(get_db),
) -> list[SyncBundleOut]:
    try:
        rows = backup_sync_service.list_sync_bundles(
            db, assignment_public_id=assignment_public_id
        )
        return [_to_sync_bundle_out(rec) for rec in rows]
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/sync/{assignment_public_id}/bundles/{bundle_public_id}/download")
def download_assignment_sync_bundle(
    assignment_public_id: str,
    bundle_public_id: str,
    db: Session = Depends(get_db),
) -> Response:
    try:
        rec, raw_bytes = backup_sync_service.read_sync_bundle_bytes(
            db,
            assignment_public_id=assignment_public_id,
            bundle_public_id=bundle_public_id,
        )
        return Response(
            content=raw_bytes,
            media_type="application/json",
            headers={
                "Content-Disposition": f'attachment; filename="sync_{rec.bundle_uuid[:8]}.sync.json"'
            },
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/sync/{assignment_public_id}/conflicts", response_model=list[SyncConflictOut])
def list_assignment_sync_conflicts(
    assignment_public_id: str,
    db: Session = Depends(get_db),
) -> list[SyncConflictOut]:
    try:
        rows = backup_sync_service.list_sync_conflicts(
            db, assignment_public_id=assignment_public_id
        )
        return [
            SyncConflictOut(
                public_id=row.public_id,
                bundle_uuid=row.bundle_uuid,
                assignment_public_id=row.assignment.public_id,
                candidate_public_id=row.candidate.public_id,
                conflict_type=row.conflict_type,
                question_ref=row.question_ref,
                existing_version=json.loads(row.existing_version_json),
                incoming_version=json.loads(row.incoming_version_json),
                resolution_status=row.resolution_status,
                created_at=row.created_at,
            )
            for row in rows
        ]
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/sync/{assignment_public_id}/imported-audit", response_model=list[ImportedAuditLogOut])
def list_assignment_imported_audit_logs(
    assignment_public_id: str,
    db: Session = Depends(get_db),
) -> list[ImportedAuditLogOut]:
    try:
        rows = backup_sync_service.list_imported_audit_logs(
            db, assignment_public_id=assignment_public_id
        )
        return [
            ImportedAuditLogOut(
                public_id=row.public_id,
                bundle_uuid=row.bundle_uuid,
                assignment_public_id=row.assignment.public_id,
                centre_code=row.centre.centre_code,
                source_sequence=row.source_sequence,
                event_type=row.event_type,
                actor_username=row.actor_username,
                target_type=row.target_type,
                target_ref=row.target_ref,
                details=json.loads(row.details_json),
                prev_hash=row.prev_hash,
                event_hash=row.event_hash,
                source_created_at=row.source_created_at,
                imported_at=row.imported_at,
            )
            for row in rows
        ]
    except ServiceError as exc:
        raise handle_service_error(exc) from exc
