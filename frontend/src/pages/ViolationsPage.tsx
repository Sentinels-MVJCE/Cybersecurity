import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  acknowledgeSetterLimitViolation,
  ApiError,
  falseAlarmSetterLimitViolation,
  fetchLeakedPapers,
  fetchSetterLimitViolations,
  manualLockBatchPaper,
  triggerViolationScan,
} from "../api/client";
import type {
  LeakedPaperReport,
  SetterLimitViolation,
  StepupIssueResponse,
} from "../api/types";
import { AdminStepupModal, EditTokenCountdown } from "../components/AdminStepupModal";

export function ViolationsPage() {
  const [violations, setViolations] = useState<SetterLimitViolation[]>([]);
  const [leakedPapers, setLeakedPapers] = useState<LeakedPaperReport[]>([]);
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [typeFilter, setTypeFilter] = useState<string>("");
  const [loading, setLoading] = useState(true);
  const [scanning, setScanning] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [reasonById, setReasonById] = useState<Record<string, string>>({});
  const [tokenByTarget, setTokenByTarget] = useState<Record<string, StepupIssueResponse>>({});
  const [pendingStepup, setPendingStepup] = useState<{
    action: "acknowledge" | "false_alarm";
    violation: SetterLimitViolation;
  } | null>(null);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [vRows, lpRows] = await Promise.all([
        fetchSetterLimitViolations({
          status: statusFilter || undefined,
          violationType: typeFilter || undefined,
        }),
        fetchLeakedPapers().catch(() => []),
      ]);
      setViolations(vRows);
      setLeakedPapers(lpRows);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load violation reports");
    } finally {
      setLoading(false);
    }
  }, [statusFilter, typeFilter]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleScan = async () => {
    setScanning(true);
    setError(null);
    setFeedback(null);
    try {
      const res = await triggerViolationScan();
      setFeedback(
        `Scanned ${res.scanned_papers} paper(s): ${res.new_violations} new, ${res.updated_violations} updated, ${res.cleared_violations} cleared (${res.open_violations} open).`
      );
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Scan failed");
    } finally {
      setScanning(false);
    }
  };

  function getActiveToken(key: string): StepupIssueResponse | null {
    const tok = tokenByTarget[key];
    if (!tok) return null;
    if (new Date(tok.expires_at).getTime() <= Date.now()) return null;
    return tok;
  }

  async function executeResolve(
    action: "acknowledge" | "false_alarm",
    violation: SetterLimitViolation,
    editToken: string
  ) {
    const reason = (reasonById[violation.public_id] ?? "").trim();
    setBusyId(violation.public_id);
    setError(null);
    setFeedback(null);
    try {
      const updated =
        action === "acknowledge"
          ? await acknowledgeSetterLimitViolation(violation.public_id, reason, editToken)
          : await falseAlarmSetterLimitViolation(violation.public_id, reason, editToken);
      setFeedback(
        `Violation ${updated.public_id} marked ${updated.status}. Note: exam continuity was never interrupted.`
      );
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update violation");
    } finally {
      setBusyId(null);
    }
  }

  function startResolve(action: "acknowledge" | "false_alarm", violation: SetterLimitViolation) {
    const reason = (reasonById[violation.public_id] ?? "").trim();
    if (reason.length < 5) {
      setError("Please provide a written reason of at least 5 characters first.");
      return;
    }
    const targetKey = violation.investigation_case_public_id || violation.public_id;
    const tok = getActiveToken(targetKey);
    if (tok) {
      void executeResolve(action, violation, tok.edit_token);
    } else {
      setPendingStepup({ action, violation });
    }
  }

  async function handleManualLockPaper(violation: SetterLimitViolation) {
    const reason = (reasonById[violation.public_id] ?? "").trim();
    if (reason.length < 5) {
      setError("Manual Lock Paper requires a written reason of at least 5 characters.");
      return;
    }
    setBusyId(violation.public_id);
    setError(null);
    setFeedback(null);
    try {
      await manualLockBatchPaper(
        violation.paper_public_id,
        reason,
        `manual-viol-${violation.public_id}-${Date.now()}`
      );
      setFeedback(
        `Manual paper lock applied to ${violation.unique_paper_key ?? violation.paper_public_id}.`
      );
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Manual paper lock failed");
    } finally {
      setBusyId(null);
    }
  }

  return (
    <div>
      <div className="page-header">
        <div>
          <h2 className="page-title">Setter-Limit Violations &amp; Paper-Leaked Reports</h2>
          <p className="page-subtitle">
            Report-only governance view. Over-limit violations mark papers as QP LEAKED (SUSPECTED) for
            investigation but NEVER lock papers, wipe keys, revoke packages, or block active candidate exams.
          </p>
        </div>
        <div className="actions-row">
          <button
            type="button"
            className="btn btn-primary"
            disabled={scanning}
            onClick={() => void handleScan()}
          >
            {scanning ? "Scanning..." : "Scan Non-Completed Papers"}
          </button>
          <Link to="/admin/recovery-cases" className="btn">
            Recovery Workflow
          </Link>
        </div>
      </div>

      {pendingStepup && (
        <AdminStepupModal
          open={true}
          title={
            pendingStepup.action === "acknowledge"
              ? "Admin Step-Up Required to Acknowledge Violation"
              : "Admin Step-Up Required to Mark False Alarm"
          }
          scopeType="INVESTIGATION"
          targetRef={
            pendingStepup.violation.investigation_case_public_id ||
            pendingStepup.violation.public_id
          }
          onClose={() => setPendingStepup(null)}
          onSuccess={(issued) => {
            const pending = pendingStepup;
            setPendingStepup(null);
            const targetKey =
              pending.violation.investigation_case_public_id || pending.violation.public_id;
            setTokenByTarget((prev) => ({ ...prev, [targetKey]: issued }));
            void executeResolve(pending.action, pending.violation, issued.edit_token);
          }}
        />
      )}

      {error && (
        <div className="alert alert-error" role="alert">
          {error}
        </div>
      )}
      {feedback && (
        <div className="alert alert-success" role="status">
          {feedback}
        </div>
      )}

      <div className="panel">
        <div className="panel-header">
          <h3 className="panel-title">Setter-Limit Violations ({violations.length})</h3>
          <div className="actions-row">
            <select
              aria-label="Filter by status"
              className="select"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
            >
              <option value="">All Statuses</option>
              <option value="OPEN">OPEN</option>
              <option value="ACKNOWLEDGED">ACKNOWLEDGED</option>
              <option value="FALSE_ALARM">FALSE_ALARM</option>
              <option value="CLEARED">CLEARED</option>
            </select>
            <select
              aria-label="Filter by violation type"
              className="select"
              value={typeFilter}
              onChange={(e) => setTypeFilter(e.target.value)}
            >
              <option value="">All Types</option>
              <option value="DIRECT_SETTER_LIMIT">DIRECT_SETTER_LIMIT</option>
              <option value="SETTER_LIMIT_SUSPECTED_PROXY">SETTER_LIMIT_SUSPECTED_PROXY</option>
            </select>
          </div>
        </div>

        {loading ? (
          <p>Loading violation records...</p>
        ) : violations.length === 0 ? (
          <p>No setter-limit violations matching the selected filters.</p>
        ) : (
          <div style={{ display: "grid", gap: "0.75rem" }}>
            {violations.map((v) => {
              const busy = busyId === v.public_id;
              const tokKey = v.investigation_case_public_id || v.public_id;
              const activeTok = getActiveToken(tokKey);
              return (
                <div key={v.public_id} className="card">
                  <div className="actions-row" style={{ justifyContent: "space-between", flexWrap: "wrap" }}>
                    <div className="actions-row" style={{ gap: "0.5rem", flexWrap: "wrap" }}>
                      <strong>{v.unique_paper_key ?? v.paper_public_id}</strong>
                      <span className="badge badge-pending">
                        {v.paper_badge ?? "QP LEAKED (SUSPECTED)"}
                      </span>
                      <span className="badge badge-rejected">{v.violation_type}</span>
                      <span className="badge badge-neutral">{v.status}</span>
                      <span className="badge badge-neutral">Severity: {v.severity}</span>
                    </div>
                    <span className="page-subtitle">
                      Detected {new Date(v.detected_at).toLocaleString()} ({v.detection_point})
                    </span>
                  </div>

                  {activeTok && (
                    <div style={{ marginTop: "0.35rem" }}>
                      <EditTokenCountdown
                        expiresAt={activeTok.expires_at}
                        onExpired={() =>
                          setTokenByTarget((prev) => {
                            const next = { ...prev };
                            delete next[tokKey];
                            return next;
                          })
                        }
                      />
                    </div>
                  )}

                  <p style={{ marginTop: "0.4rem" }}>
                    <strong>Setter:</strong> <code>{v.setter_username}</code> ·{" "}
                    <strong>Count / Limit:</strong>{" "}
                    <span className="mono">
                      {v.question_count} / {v.limit_value}
                    </span>{" "}
                    · <strong>Paper Version:</strong> v{v.paper_version} ·{" "}
                    <strong>Question Refs ({v.question_public_ids.length}):</strong>{" "}
                    <span className="mono">{v.question_public_ids.slice(0, 8).join(", ")}</span>
                  </p>
                  <p className="page-subtitle" style={{ marginTop: "0.2rem" }}>
                    {v.indicator_notice}
                  </p>
                  {v.resolution_reason && (
                    <p style={{ marginTop: "0.25rem" }}>
                      <strong>Resolution ({v.resolved_by_username ?? "system"}):</strong>{" "}
                      {v.resolution_reason}
                    </p>
                  )}

                  <div className="actions-row" style={{ marginTop: "0.5rem", flexWrap: "wrap", gap: "0.5rem" }}>
                    <Link to={`/admin/batch-papers/${v.paper_public_id}`} className="btn btn-sm">
                      Open Paper
                    </Link>
                    {v.investigation_case_public_id && (
                      <Link
                        to={`/admin/investigations/${v.investigation_case_public_id}`}
                        className="btn btn-sm"
                      >
                        Open Case ({v.investigation_case_reference})
                      </Link>
                    )}
                    <Link to="/admin/recovery-cases" className="btn btn-sm">
                      Start Recovery / Replacement
                    </Link>

                    {(v.status === "OPEN" || v.status === "ACKNOWLEDGED") && (
                      <>
                        <input
                          type="text"
                          className="input"
                          aria-label={`Resolution reason for ${v.public_id}`}
                          placeholder="Written reason (>= 5 chars)..."
                          value={reasonById[v.public_id] ?? ""}
                          onChange={(e) =>
                            setReasonById((prev) => ({ ...prev, [v.public_id]: e.target.value }))
                          }
                          style={{ minWidth: "220px" }}
                        />
                        {v.status === "OPEN" && (
                          <button
                            type="button"
                            className="btn btn-sm btn-primary"
                            disabled={busy}
                            onClick={() => startResolve("acknowledge", v)}
                          >
                            Acknowledge (Step-Up)
                          </button>
                        )}
                        <button
                          type="button"
                          className="btn btn-sm"
                          disabled={busy}
                          onClick={() => startResolve("false_alarm", v)}
                        >
                          False Alarm (Step-Up)
                        </button>
                        <button
                          type="button"
                          className="btn btn-sm btn-danger"
                          disabled={busy}
                          onClick={() => void handleManualLockPaper(v)}
                        >
                          Manual Lock Paper
                        </button>
                      </>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      <div className="panel" style={{ marginTop: "1rem" }}>
        <div className="panel-header">
          <h3 className="panel-title">Paper-Leaked Incident Report ({leakedPapers.length})</h3>
        </div>
        {leakedPapers.length === 0 ? (
          <p>No papers are currently or historically flagged as PAPER LEAKED.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Unique Paper Key</th>
                  <th>Version / Status</th>
                  <th>Setter Ref</th>
                  <th>Question Ref</th>
                  <th>Reporter / Source</th>
                  <th>Flag</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {leakedPapers.map((lp) => (
                  <tr key={lp.paper_public_id}>
                    <td className="mono">{lp.unique_paper_key}</td>
                    <td>
                      v{lp.version_number} ·{" "}
                      <span className="badge badge-rejected">
                        {lp.is_paper_leaked ? "PAPER LEAKED" : lp.leak_status}
                      </span>{" "}
                      <span className="badge badge-neutral">{lp.leak_status}</span>
                    </td>
                    <td className="mono">{lp.leaked_setter_username ?? "—"}</td>
                    <td className="mono">{lp.leaked_question_public_id ?? "—"}</td>
                    <td>
                      {lp.reporter_username ?? "—"} ({lp.leak_source ?? "—"})
                    </td>
                    <td>
                      <span className="badge badge-pending">{lp.investigation_flag}</span>
                    </td>
                    <td>
                      <div className="actions-row">
                        <Link to={`/admin/batch-papers/${lp.paper_public_id}`} className="btn btn-sm">
                          Paper
                        </Link>
                        {lp.investigation_case_public_id && (
                          <Link
                            to={`/admin/investigations/${lp.investigation_case_public_id}`}
                            className="btn btn-sm"
                          >
                            Case
                          </Link>
                        )}
                      </div>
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
