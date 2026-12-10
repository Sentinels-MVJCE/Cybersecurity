import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, fetchRecoveryCases, fetchRecoveryOverview } from "../api/client";
import type {
  RecoveryCaseSummary,
  RecoveryOverview,
  RecoveryStatus,
} from "../api/types";

const STATUS_OPTIONS: Array<{ value: RecoveryStatus | ""; label: string }> = [
  { value: "", label: "All Recovery Statuses" },
  { value: "RECOVERY_REQUIRED", label: "Recovery Required" },
  { value: "AWAITING_REPLACEMENT", label: "Awaiting Replacement" },
  { value: "PENDING_APPROVAL", label: "Pending Approval" },
  { value: "REPLACEMENT_REJECTED", label: "Replacement Rejected" },
  { value: "APPROVED_AWAITING_REGENERATION", label: "Awaiting Regeneration" },
  { value: "REGENERATION_FAILED", label: "Regeneration Failed" },
  { value: "VALIDATED_AWAITING_PACKAGING", label: "Validated (Awaiting Packaging)" },
  { value: "READY_FOR_RELEASE", label: "Ready For Phase 3C Release" },
  { value: "RECOVERED", label: "Recovered" },
];

export function RecoveryManagementPage() {
  const [overview, setOverview] = useState<RecoveryOverview | null>(null);
  const [cases, setCases] = useState<RecoveryCaseSummary[]>([]);
  const [statusFilter, setStatusFilter] = useState<RecoveryStatus | "">("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [ov, rows] = await Promise.all([
        fetchRecoveryOverview(),
        fetchRecoveryCases(statusFilter),
      ]);
      setOverview(ov);
      setCases(rows);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load recovery cases");
    } finally {
      setLoading(false);
    }
  }, [statusFilter]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  return (
    <div>
      <div className="page-header">
        <div>
          <h2 className="page-title">Examination Recovery Workflow</h2>
          <p className="page-subtitle">
            Manage post-compromise replacement questions, immutable paper regeneration, package re-issuance, and fresh Phase 3C release recovery.
          </p>
        </div>
        <button type="button" className="btn" onClick={() => void loadData()}>
          Refresh
        </button>
      </div>

      <div className="alert alert-info" role="note">
        Recovery creates a new immutable paper version while preserving compromised question history, saved candidate answers, encrypted backups, and hash-chained audit logs. Locked exams remain LEAK_LOCKED until a fresh Phase 3C release completes with a new centre authorization code and 3-of-5 custodian Shamir shares.
      </div>

      {overview && (
        <div className="card-grid">
          <div className="card">
            <div className="card-label">Recovery Required</div>
            <div className="card-value">{overview.recovery_required}</div>
          </div>
          <div className="card">
            <div className="card-label">Awaiting Replacement</div>
            <div className="card-value">{overview.awaiting_replacement}</div>
          </div>
          <div className="card">
            <div className="card-label">Pending Approval</div>
            <div className="card-value">{overview.pending_approval}</div>
          </div>
          <div className="card">
            <div className="card-label">Rejected Replacements</div>
            <div className="card-value">{overview.rejected_replacements}</div>
          </div>
          <div className="card">
            <div className="card-label">Awaiting Regeneration</div>
            <div className="card-value">{overview.awaiting_regeneration}</div>
          </div>
          <div className="card">
            <div className="card-label">Regeneration Failures</div>
            <div className="card-value">{overview.regeneration_failures}</div>
          </div>
          <div className="card">
            <div className="card-label">Awaiting Packaging</div>
            <div className="card-value">{overview.awaiting_packaging}</div>
          </div>
          <div className="card">
            <div className="card-label">Ready For Release</div>
            <div className="card-value">{overview.ready_for_release}</div>
          </div>
          <div className="card">
            <div className="card-label">Recovered</div>
            <div className="card-value">{overview.recovered}</div>
          </div>
        </div>
      )}

      {error && (
        <div className="alert alert-error" role="alert">
          {error}
        </div>
      )}

      <div className="panel">
        <div className="panel-header">
          <h3 className="panel-title">Recovery Cases ({cases.length})</h3>
          <select
            aria-label="Filter recovery cases by status"
            className="select"
            style={{ maxWidth: 280 }}
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value as RecoveryStatus | "")}
          >
            {STATUS_OPTIONS.map((opt) => (
              <option key={opt.value || "ALL"} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </div>

        {loading ? (
          <p>Loading recovery cases...</p>
        ) : cases.length === 0 ? (
          <p>No recovery cases match the current filter.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Case Ref</th>
                  <th>Investigation</th>
                  <th>Compromised Q</th>
                  <th>Topic / Difficulty</th>
                  <th>Affected Paper</th>
                  <th>Regenerated Paper</th>
                  <th>Replacement</th>
                  <th>Assignments</th>
                  <th>Policy</th>
                  <th>Status</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {cases.map((c) => (
                  <tr key={c.public_id}>
                    <td>{c.case_reference}</td>
                    <td>{c.investigation_reference ?? "Manual Block"}</td>
                    <td>
                      <code>{c.compromised_question_public_id.slice(0, 8)}...</code>
                      <div>
                        <span className="badge badge-rejected">
                          {c.compromised_question_security_status}
                        </span>
                      </div>
                    </td>
                    <td>
                      {c.topic_name} ({c.difficulty})
                    </td>
                    <td>
                      <code>{c.affected_paper_public_id.slice(0, 8)}...</code> v{c.affected_paper_version}
                    </td>
                    <td>
                      {c.regenerated_paper_public_id ? (
                        <>
                          <code>{c.regenerated_paper_public_id.slice(0, 8)}...</code> v
                          {c.regenerated_paper_version}
                        </>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td>
                      {c.approved_replacement_public_id ? (
                        <code>{c.approved_replacement_public_id.slice(0, 8)}...</code>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td>{c.affected_assignments_count}</td>
                    <td>{c.active_exam_policy}</td>
                    <td>
                      <span
                        className={
                          c.recovery_status === "RECOVERED"
                            ? "badge badge-approved"
                            : c.recovery_status === "REGENERATION_FAILED" ||
                                c.recovery_status === "REPLACEMENT_REJECTED"
                              ? "badge badge-rejected"
                              : "badge badge-neutral"
                        }
                      >
                        {c.recovery_status}
                      </span>
                    </td>
                    <td>
                      <Link
                        className="btn btn-sm btn-primary"
                        to={`/admin/recovery-cases/${c.public_id}`}
                      >
                        Manage
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
