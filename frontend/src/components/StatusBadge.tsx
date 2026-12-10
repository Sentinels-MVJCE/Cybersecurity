import type { AssignmentStatus, QuestionStatus } from "../api/types";

export function StatusBadge({ status }: { status: QuestionStatus }) {
  const cls =
    status === "APPROVED"
      ? "badge badge-approved"
      : status === "REJECTED"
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

export function IntegrityBadge({ valid }: { valid: boolean }) {
  return (
    <span className={valid ? "badge badge-valid" : "badge badge-tampered"}>
      {valid ? "VERIFIED" : "TAMPERED"}
    </span>
  );
}
