import type {
  AssignmentStatus,
  PackageStatus,
  QuestionStatus,
  ReadinessStatus,
  ReleaseStatus,
} from "../api/types";

export function StatusBadge({ status }: { status: QuestionStatus }) {
  const cls =
    status === "APPROVED"
      ? "badge badge-approved"
      : status === "REJECTED" || status === "LEAKED" || status === "LOCKED"
        ? "badge badge-rejected"
        : "badge badge-pending";
  return <span className={cls}>{status}</span>;
}

export function AssignmentStatusBadge({ status }: { status: AssignmentStatus }) {
  const cls =
    status === "ACTIVE" || status === "COMPLETED"
      ? "badge badge-approved"
      : status === "REVOKED" || status === "CANCELLED"
        ? "badge badge-rejected"
        : status === "SCHEDULED"
          ? "badge badge-pending"
          : "badge badge-neutral";
  return <span className={cls}>{status}</span>;
}

export function PackageStatusBadge({ status }: { status: PackageStatus }) {
  const cls =
    status === "ACTIVE"
      ? "badge badge-approved"
      : status === "REVOKED" || status === "FAILED"
        ? "badge badge-rejected"
        : status === "GENERATED" || status === "GENERATING"
          ? "badge badge-pending"
          : "badge badge-neutral";
  return <span className={cls}>{status}</span>;
}

export function ReadinessStatusBadge({
  status,
  valid = true,
}: {
  status: ReadinessStatus;
  valid?: boolean;
}) {
  const cls =
    status === "READY_FOR_OFFLINE_EXAM" && valid
      ? "badge badge-approved"
      : "badge badge-rejected";
  return (
    <span className={cls}>
      {valid ? status : `${status} (INVALIDATED)`}
    </span>
  );
}

export function IntegrityBadge({ valid }: { valid: boolean }) {
  return (
    <span className={valid ? "badge badge-valid" : "badge badge-tampered"}>
      {valid ? "VERIFIED" : "TAMPERED"}
    </span>
  );
}

export function ReleaseStatusBadge({ status }: { status: ReleaseStatus }) {
  const cls =
    status === "DECRYPTED" || status === "AUTHORIZED"
      ? "badge badge-approved"
      : status === "FAILED" ||
          status === "REVOKED" ||
          status === "INTERRUPTED" ||
          status === "EXPIRED"
        ? "badge badge-rejected"
        : status === "VERIFYING" || status === "PENDING"
          ? "badge badge-pending"
          : "badge badge-neutral";
  return <span className={cls}>{status}</span>;
}
