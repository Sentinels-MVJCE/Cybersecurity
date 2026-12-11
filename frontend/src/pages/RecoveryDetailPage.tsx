import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import {
  ApiError,
  approveRecoveryReplacement,
  fetchRecoveryCaseDetail,
  packageAndPrepareRecovery,
  regenerateRecoveryPaper,
  rejectRecoveryReplacement,
  requestRecoveryReplacement,
} from "../api/client";
import type {
  ActiveExamRecoveryPolicy,
  RecoveryCaseDetail,
  RegenerationMode,
  StepupIssueResponse,
} from "../api/types";
import { AdminStepupModal, EditTokenCountdown } from "../components/AdminStepupModal";

export function RecoveryDetailPage() {
  const { casePublicId } = useParams<{ casePublicId: string }>();
  const [detail, setDetail] = useState<RecoveryCaseDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);

  const [setterUsername, setSetterUsername] = useState("");
  const [requestNote, setRequestNote] = useState("");
  const [decisionReason, setDecisionReason] = useState("");
  const [policyChoice, setPolicyChoice] = useState<ActiveExamRecoveryPolicy>("RESTART_REQUIRED");
  const [policyReason, setPolicyReason] = useState("");
  const [regenMode, setRegenMode] = useState<RegenerationMode>("MINIMAL_CHANGE");

  const [stepupToken, setStepupToken] = useState<StepupIssueResponse | null>(null);
  const [showStepupModal, setShowStepupModal] = useState(false);
  const [pendingAction, setPendingAction] = useState<((tok: string) => Promise<void>) | null>(
    null
  );

  const loadDetail = useCallback(async () => {
    if (!casePublicId) return;
    setLoading(true);
    setError(null);
    try {
      const data = await fetchRecoveryCaseDetail(casePublicId);
      setDetail(data);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load recovery case detail");
    } finally {
      setLoading(false);
    }
  }, [casePublicId]);

  useEffect(() => {
    void loadDetail();
  }, [loadDetail]);

  async function executeWithStepup(action: (editToken: string) => Promise<void>) {
    if (!stepupToken) {
      setPendingAction(() => action);
      setShowStepupModal(true);
      return;
    }
    setBusy(true);
    setError(null);
    setFeedback(null);
    try {
      await action(stepupToken.edit_token);
      await loadDetail();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Recovery step-up action failed");
    } finally {
      setBusy(false);
    }
  }

  const handleRequestReplacement = async (e: FormEvent) => {
    e.preventDefault();
    if (!detail) return;
    setBusy(true);
    setError(null);
    setFeedback(null);
    try {
      await requestRecoveryReplacement(detail.public_id, {
        ...(setterUsername.trim() ? { setter_username: setterUsername.trim() } : {}),
        ...(requestNote.trim() ? { note: requestNote.trim() } : {}),
      });
      setRequestNote("");
      setFeedback("Replacement request created for target setter.");
      await loadDetail();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to request replacement");
    } finally {
      setBusy(false);
    }
  };

  if (loading) return <div className="panel">Loading recovery case...</div>;
  if (!detail) {
    return (
      <div className="panel">
        <p className="alert alert-error">{error ?? "Recovery case not found"}</p>
        <Link to="/admin/recovery-cases">Back to Recovery Cases</Link>
      </div>
    );
  }

  return (
    <div>
      <div className="page-header">
        <div>
          <h2 className="page-title">
            Recovery Case {detail.case_reference} ({detail.recovery_status})
          </h2>
          <p className="page-subtitle">
            Compromised Question {detail.compromised_question_public_id} | Topic: {detail.topic_name} ({detail.difficulty}) | Original Setter: {detail.original_setter_username}
          </p>
        </div>
        <div className="actions-row">
          <Link to="/admin/recovery-cases" className="btn">
            Back to Cases
          </Link>
          <button
            type="button"
            className="btn"
            onClick={() => setShowStepupModal(true)}
          >
            {stepupToken ? "Step-Up Active" : "Authorize Step-Up (TOTP)"}
          </button>
        </div>
      </div>

      {stepupToken && (
        <div className="panel" style={{ marginBottom: "1rem" }}>
          <EditTokenCountdown
            expiresAt={stepupToken.expires_at}
            onExpired={() => setStepupToken(null)}
          />
        </div>
      )}

      {showStepupModal && (
        <AdminStepupModal
          open={showStepupModal}
          scopeType="INVESTIGATION"
          targetRef={detail.public_id}
          title={`Step-Up Verification for Recovery Case ${detail.case_reference}`}
          onClose={() => {
            setShowStepupModal(false);
            setPendingAction(null);
          }}
          onSuccess={(tok) => {
            setStepupToken(tok);
            setShowStepupModal(false);
            if (pendingAction) {
              const fn = pendingAction;
              setPendingAction(null);
              setBusy(true);
              void fn(tok.edit_token)
                .then(() => loadDetail())
                .catch((err) =>
                  setError(err instanceof ApiError ? err.message : "Action failed")
                )
                .finally(() => setBusy(false));
            }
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

      {detail.failure_reason && (
        <div className="alert alert-error" role="alert">
          <strong>Failure / Rejection Reason:</strong> {detail.failure_reason}
        </div>
      )}

      <div className="card-grid">
        <div className="card">
          <div className="card-label">Affected Paper</div>
          <div className="card-value">
            v{detail.affected_paper_version}
          </div>
          <div className="page-subtitle mono">
            {detail.affected_paper_unique_key ?? detail.affected_paper_public_id}
          </div>
        </div>
        <div className="card">
          <div className="card-label">Regenerated Paper</div>
          <div className="card-value">
            {detail.regenerated_paper_version ? `v${detail.regenerated_paper_version}` : "—"}
          </div>
          <div className="page-subtitle mono">
            {detail.regenerated_paper_unique_key ??
              detail.regenerated_paper_public_id ??
              "Pending regeneration"}
          </div>
          {detail.regeneration_mode && (
            <div className="page-subtitle">Mode: {detail.regeneration_mode}</div>
          )}
        </div>
        <div className="card">
          <div className="card-label">Validation Passed</div>
          <div className="card-value">
            {detail.validation_passed === null
              ? "—"
              : detail.validation_passed
                ? "PASS"
                : "FAILED"}
          </div>
        </div>
        <div className="card">
          <div className="card-label">Active Exam Policy</div>
          <div className="card-value" style={{ fontSize: "1rem" }}>
            {detail.active_exam_policy}
          </div>
        </div>
      </div>

      {detail.recovery_status === "READY_FOR_RELEASE" && (
        <div className="alert alert-info" role="status">
          Fresh encrypted packages are prepared, while the session stays LEAK_LOCKED until a fresh Phase 3C release completes.{" "}
          <Link to="/admin/secure-release">Open Secure Release Console</Link> to re-arm the release, issue a new centre authorization code, and collect 3-of-5 custodian Shamir shares.
        </div>
      )}

      <div className="panel">
        <h3 className="panel-title">1. Request Replacement Question From Setter</h3>
        <form className="form-grid" onSubmit={(e) => void handleRequestReplacement(e)}>
          <div className="form-row-2">
            <div className="field">
              <label htmlFor="setter_username">Target Setter (optional; defaults to original setter)</label>
              <input
                id="setter_username"
                className="input"
                value={setterUsername}
                onChange={(e) => setSetterUsername(e.target.value)}
                placeholder={detail.original_setter_username}
              />
            </div>
            <div className="field">
              <label htmlFor="req_note">Non-confidential Instructions For Setter</label>
              <input
                id="req_note"
                className="input"
                value={requestNote}
                onChange={(e) => setRequestNote(e.target.value)}
                placeholder="Write a distinct replacement question for this topic and difficulty"
              />
            </div>
          </div>
          <div className="actions-row">
            <button
              type="submit"
              className="btn btn-primary"
              disabled={busy || detail.recovery_status === "RECOVERED"}
            >
              Send Replacement Request
            </button>
          </div>
        </form>
      </div>

      <div className="panel">
        <h3 className="panel-title">2. Submitted Candidate Replacements ({detail.candidate_replacements.length})</h3>
        <div className="field" style={{ marginBottom: "0.75rem" }}>
          <label htmlFor="decision_reason">Mandatory Written Reason For Approval or Rejection</label>
          <input
            id="decision_reason"
            className="input"
            value={decisionReason}
            onChange={(e) => setDecisionReason(e.target.value)}
            placeholder="Document review decision (>= 5 chars)"
          />
        </div>
        {detail.candidate_replacements.length === 0 ? (
          <p>No replacement questions have been submitted yet.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Replacement Ref</th>
                  <th>Setter</th>
                  <th>Topic / Difficulty</th>
                  <th>Status</th>
                  <th>Duplicate Screening</th>
                  <th>Actions (Step-Up Required)</th>
                </tr>
              </thead>
              <tbody>
                {detail.candidate_replacements.map((rep) => (
                  <tr key={rep.public_id}>
                    <td>
                      <code>{rep.public_id}</code>
                    </td>
                    <td>{rep.setter_username}</td>
                    <td>
                      {rep.topic_name} ({rep.difficulty})
                    </td>
                    <td>{rep.status}</td>
                    <td>
                      <span
                        className={
                          rep.duplicate_flag_status === "FLAGGED"
                            ? "badge badge-rejected"
                            : "badge badge-neutral"
                        }
                      >
                        {rep.duplicate_flag_status}
                      </span>
                    </td>
                    <td>
                      {rep.status === "PENDING" ? (
                        <div className="actions-row">
                          <button
                            type="button"
                            className="btn btn-sm btn-primary"
                            disabled={busy}
                            onClick={() =>
                              void executeWithStepup(async (tok) => {
                                await approveRecoveryReplacement(
                                  detail.public_id,
                                  rep.public_id,
                                  decisionReason,
                                  tok
                                );
                                setDecisionReason("");
                                setFeedback(
                                  `Replacement ${rep.public_id} approved. Original compromised question is PERMANENTLY_BLOCKED.`
                                );
                              })
                            }
                          >
                            Approve Replacement
                          </button>
                          <button
                            type="button"
                            className="btn btn-sm"
                            disabled={busy}
                            onClick={() =>
                              void executeWithStepup(async (tok) => {
                                await rejectRecoveryReplacement(
                                  detail.public_id,
                                  rep.public_id,
                                  decisionReason,
                                  tok
                                );
                                setDecisionReason("");
                                setFeedback(`Replacement ${rep.public_id} rejected.`);
                              })
                            }
                          >
                            Reject Replacement
                          </button>
                        </div>
                      ) : (
                        <span className="badge badge-neutral">{rep.status}</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="panel">
        <h3 className="panel-title">3. Regenerate &amp; Validate New Paper Version</h3>
        <p className="page-subtitle">
          Creates a new immutable paper version swapping compromised/locked question(s) and runs the independent validator against all generation constraints. Minimal change automatically falls back to full regeneration if constraints require it.
        </p>
        <div className="actions-row" style={{ gap: "0.75rem", flexWrap: "wrap", marginBottom: "0.6rem" }}>
          <label htmlFor="regen_mode_select">
            <strong>Regeneration Mode:</strong>
          </label>
          <select
            id="regen_mode_select"
            className="select"
            value={regenMode}
            onChange={(e) => setRegenMode(e.target.value as RegenerationMode)}
          >
            <option value="MINIMAL_CHANGE">
              MINIMAL_CHANGE (keep unaffected questions fixed; fallback to full on conflict)
            </option>
            <option value="FULL">FULL (rebuild entire paper while anchoring replacement)</option>
          </select>
        </div>
        <div className="actions-row">
          <button
            type="button"
            className="btn btn-primary"
            disabled={
              busy ||
              !["APPROVED_AWAITING_REGENERATION", "REGENERATION_FAILED"].includes(
                detail.recovery_status
              )
            }
            onClick={() =>
              void executeWithStepup(async (tok) => {
                const updated = await regenerateRecoveryPaper(detail.public_id, tok, regenMode);
                setFeedback(
                  `New paper version regenerated (${updated.regeneration_mode ?? regenMode})${
                    updated.fallback_reason ? ` — fallback: ${updated.fallback_reason}` : ""
                  }.`
                );
              })
            }
          >
            Regenerate &amp; Validate Paper
          </button>
        </div>
        {detail.validation_report && (
          <pre style={{ marginTop: "0.75rem", whiteSpace: "pre-wrap" }}>
            {JSON.stringify(detail.validation_report, null, 2)}
          </pre>
        )}
      </div>

      <div className="panel">
        <h3 className="panel-title">4. Package New Version & Select Active Exam Policy</h3>
        <div className="form-row-2">
          <div className="field">
            <label htmlFor="active_exam_policy">Active Exam Recovery Policy</label>
            <select
              id="active_exam_policy"
              className="select"
              value={policyChoice}
              onChange={(e) => setPolicyChoice(e.target.value as ActiveExamRecoveryPolicy)}
            >
              <option value="RESTART_REQUIRED">RESTART_REQUIRED (invalidate sessions, keep answers/backups)</option>
              <option value="RESUME_FROM_CHECKPOINT">RESUME_FROM_CHECKPOINT (preserve sessions & remap slot)</option>
              <option value="MANUAL_ADMIN_DECISION">MANUAL_ADMIN_DECISION (hold for explicit review)</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="policy_reason">Mandatory Policy Justification</label>
            <input
              id="policy_reason"
              className="input"
              value={policyReason}
              onChange={(e) => setPolicyReason(e.target.value)}
              placeholder="Explain continuity & restart decision (>= 5 chars)"
            />
          </div>
        </div>
        <div className="actions-row" style={{ marginTop: "0.75rem" }}>
          <button
            type="button"
            className="btn btn-primary"
            disabled={
              busy ||
              !["VALIDATED_AWAITING_PACKAGING", "READY_FOR_RELEASE"].includes(
                detail.recovery_status
              )
            }
            onClick={() =>
              void executeWithStepup(async (tok) => {
                await packageAndPrepareRecovery(detail.public_id, policyChoice, policyReason, tok);
                setPolicyReason("");
                setFeedback(
                  "Fresh encrypted packages prepared. Complete Phase 3C re-arm, new auth code, and 3-of-5 Shamir release to unlock the exam."
                );
              })
            }
          >
            Generate Recovery Packages & Prepare Release
          </button>
        </div>
      </div>

      <div className="panel">
        <h3 className="panel-title">Affected Assignments & Packages ({detail.affected_assignments.length})</h3>
        <pre style={{ whiteSpace: "pre-wrap" }}>
          {JSON.stringify(
            {
              assignments: detail.affected_assignments,
              packages: detail.package_snapshots,
            },
            null,
            2
          )}
        </pre>
      </div>

      <div className="panel">
        <h3 className="panel-title">Recovery Audit History ({detail.history.length})</h3>
        {detail.history.length === 0 ? (
          <p>No transitions logged yet.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Transition</th>
                  <th>Actor</th>
                  <th>Reason</th>
                  <th>Time</th>
                </tr>
              </thead>
              <tbody>
                {detail.history.map((h) => (
                  <tr key={h.public_id}>
                    <td>
                      {h.from_status ?? "INIT"} -&gt; {h.to_status}
                    </td>
                    <td>{h.actor_username}</td>
                    <td>{h.reason ?? "—"}</td>
                    <td>{new Date(h.created_at).toLocaleString()}</td>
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
