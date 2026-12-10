import type { QuestionStatus } from "../api/types";

export function StatusBadge({ status }: { status: QuestionStatus }) {
  const cls =
    status === "APPROVED"
      ? "badge badge-approved"
      : status === "REJECTED"
        ? "badge badge-rejected"
        : "badge badge-pending";
  return <span className={cls}>{status}</span>;
}

export function IntegrityBadge({ valid }: { valid: boolean }) {
  return (
    <span className={valid ? "badge badge-valid" : "badge badge-tampered"}>
      {valid ? "VERIFIED" : "TAMPERED"}
    </span>
  );
}
