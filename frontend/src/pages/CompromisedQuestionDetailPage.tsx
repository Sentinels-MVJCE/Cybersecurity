import { useEffect, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import {
  ApiError,
  approveCompromisedReplacement,
  clearDuplicateFlagOnReplacement,
  clearFalseAlarmQuestionSecurity,
  fetchCompromisedQuestionDetail,
  permanentlyBlockQuestion,
  rejectCompromisedReplacement,
} from "../api/client";
import type { CompromisedQuestionDetail, StepupIssueResponse } from "../api/types";
import { AdminStepupModal, EditTokenCountdown } from "../components/AdminStepupModal";

export function CompromisedQuestionDetailPage() {
  const { questionPublicId } = useParams<{ questionPublicId: string }>();
  const [detail, setDetail] = useState<CompromisedQuestionDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);

  const [reasonInput, setReasonInput] = useState("");
  const [pendingTarget, setPendingTarget] = useState<string | null>(null);
  const [tokensByTarget, setTokensByTarget] = useState<Record<string, StepupIssueResponse>>({});
  const [busy, setBusy] = useState(false);

  async function loadDetail() {
    if (!questionPublicId) return;
    setLoading(true);
    setError(null);
    try {
      const data = await fetchCompromisedQuestionDetail(questionPublicId);
      setDetail(data);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load compromised question");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void loadDetail();
  }, [questionPublicId]);

  const getToken = (ref: string): StepupIssueResponse | null => tokensByTarget[ref] ?? null;

  async function runWithStepup(targetRef: string, fn: (editToken: string) => Promise<void>) {
    const tok = getToken(targetRef);
    if (!tok) {
      setPendingTarget(targetRef);
      return;
    }
    setBusy(true);
    setError(null);
    setFeedback(null);
    try {
      await fn(tok.edit_token);
      setReasonInput("");
      await loadDetail();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Operation failed");
    } finally {
      setBusy(false);
    }
  }

  const handlePermanentlyBlock = async (e: FormEvent) => {
    e.preventDefault();
    if (!detail) return;
    await runWithStepup(detail.question_public_id, async (tok) => {
      await permanentlyBlockQuestion(detail.question_public_id, reasonInput, tok);
      setFeedback("Question escalated to PERMANENTLY_BLOCKED.");
    });
  };

  const handleClearFalseAlarm = async () => {
    if (!detail) return;
    await runWithStepup(detail.question_public_id, async (tok) => {
      await clearFalseAlarmQuestionSecurity(detail.question_public_id, reasonInput, tok);
      setFeedback("Question cleared to ACTIVE via documented false-alarm decision.");
    });
  };

  if (loading) return <div className="panel">Loading compromised question detail...</div>;
  if (!detail) {
    return (
      <div className="panel">
        <p className="alert alert-error">{error ?? "Question not found"}</p>
        <Link to="/admin/compromised-questions">Back to Compromised Questions</Link>
      </div>
    );
  }

  const qToken = getToken(detail.question_public_id);

  return (
    <div>
      <header className="page-header">
        <div>
          <h2 className="page-title">
            Question <span className="mono">{detail.question_public_id}</span> —{" "}
            <span className="badge badge-rejected">{detail.security_status}</span>
          </h2>
          <p className="page-subtitle">{detail.quarantine_limitation_notice}</p>
        </div>
        <Link to="/admin/compromised-questions" className="btn-secondary">
          All Compromised Questions
        </Link>
      </header>

      {error && <div className="alert alert-error">{error}</div>}
      {feedback && <div className="alert alert-success">{feedback}</div>}

      {pendingTarget && (
        <AdminStepupModal
          open={true}
          title={`Step-Up Verification Required (${pendingTarget})`}
          scopeType="INVESTIGATION"
          targetRef={pendingTarget}
          onClose={() => setPendingTarget(null)}
          onSuccess={(issued) => {
            setTokensByTarget((prev) => ({ ...prev, [pendingTarget]: issued }));
            setPendingTarget(null);
          }}
        />
      )}

      {/* Provenance & Version Summary */}
      <section className="panel" aria-label="Provenance and Security Summary">
        <div className="panel-header">
          <h3 className="panel-title">Provenance &amp; Custody State</h3>
          {qToken && (
            <EditTokenCountdown
              expiresAt={qToken.expires_at}
              onExpired={() =>
                setTokensByTarget((prev) => {
                  const next = { ...prev };
                  delete next[detail.question_public_id];
                  return next;
                })
              }
            />
          )}
        </div>
        <div className="metric-grid" style={{ marginBottom: "1rem" }}>
          <div className="metric-card">
            <div className="metric-label">Topic &amp; Difficulty</div>
            <strong>
              {detail.topic_name} ({detail.difficulty})
            </strong>
          </div>
          <div className="metric-card">
            <div className="metric-label">Creator</div>
            <strong>{detail.provenance.creator.username}</strong>
          </div>
          <div className="metric-card">
            <div className="metric-label">Last Editor</div>
            <strong>{detail.provenance.last_editor.username}</strong>
          </div>
          <div className="metric-card">
            <div className="metric-label">Approver</div>
            <strong>{detail.provenance.approver.username}</strong>
          </div>
        </div>

        {detail.provenance.version_history.length === 0 ? (
          <p className="page-subtitle">Version fingerprints: NOT AVAILABLE (legacy pre-Task 5 record).</p>
        ) : (
          <div className="table-wrap" style={{ marginBottom: "1rem" }}>
            <table>
              <thead>
                <tr>
                  <th>Version</th>
                  <th>Action</th>
                  <th>Author</th>
                  <th>Via</th>
                  <th>Text SHA-256</th>
                  <th>Timestamp</th>
                </tr>
              </thead>
              <tbody>
                {detail.provenance.version_history.map((v) => (
                  <tr key={v.version_number}>
                    <td>v{v.version_number}</td>
                    <td>{v.action}</td>
                    <td>{v.author_username}</td>
                    <td>{v.created_via}</td>
                    <td className="mono">{v.exact_text_sha256.slice(0, 16)}...</td>
                    <td>{new Date(v.timestamp).toLocaleString()}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {(detail.security_status === "QUARANTINED" || detail.security_status === "SUSPECTED") && (
          <form onSubmit={handlePermanentlyBlock} className="form-grid security-zone" style={{ padding: "1rem" }}>
            <label className="field-block" style={{ gridColumn: "1 / -1" }}>
              <span>Written Security Disposition Reason *</span>
              <input
                required
                minLength={5}
                value={reasonInput}
                onChange={(e) => setReasonInput(e.target.value)}
                placeholder="Document permanent block or false-alarm clearance reason..."
              />
            </label>
            <div className="actions-row">
              {detail.security_status === "QUARANTINED" && (
                <button type="submit" className="btn-primary" disabled={busy}>
                  {qToken ? "Permanently Block" : "Verify Step-Up & Permanently Block"}
                </button>
              )}
              <button type="button" className="btn-secondary" disabled={busy} onClick={handleClearFalseAlarm}>
                {qToken ? "Clear False Alarm (Return to ACTIVE)" : "Verify Step-Up & Clear False Alarm"}
              </button>
            </div>
          </form>
        )}
      </section>

      {/* Affected Papers */}
      <section className="panel" aria-label="Affected Papers">
        <div className="panel-header">
          <h3 className="panel-title">Affected Papers &amp; Package Status ({detail.affected_papers.length})</h3>
        </div>
        {detail.affected_papers.length === 0 ? (
          <p className="page-subtitle">No generated papers reference this question.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Paper Ref</th>
                  <th>Version</th>
                  <th>State Snapshot</th>
                  <th>Lock State</th>
                  <th>Packages</th>
                  <th>Releases</th>
                  <th>Revoked</th>
                </tr>
              </thead>
              <tbody>
                {detail.affected_papers.map((ap) => (
                  <tr key={ap.public_id}>
                    <td className="mono">{ap.paper_public_id}</td>
                    <td>{ap.question_version_number ? `v${ap.question_version_number}` : "NOT AVAILABLE"}</td>
                    <td>{ap.paper_state_snapshot}</td>
                    <td>{ap.paper_leak_status}</td>
                    <td>{ap.package_statuses.join(", ") || "NONE"}</td>
                    <td>{ap.release_statuses.join(", ") || "NONE"}</td>
                    <td>{ap.package_revoked_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Replacements */}
      <section className="panel" aria-label="Replacement Questions">
        <div className="panel-header">
          <h3 className="panel-title">Linked Replacements &amp; Approval ({detail.replacements.length})</h3>
        </div>
        {detail.replacements.length === 0 ? (
          <p className="page-subtitle">No replacement questions submitted yet.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Replacement Ref</th>
                  <th>Setter</th>
                  <th>Status</th>
                  <th>Derivative Flag</th>
                  <th>Reason &amp; Step-Up Review</th>
                </tr>
              </thead>
              <tbody>
                {detail.replacements.map((rep) => {
                  const rTok = getToken(rep.public_id);
                  const isFlagged = rep.duplicate_flag_status === "FLAGGED";
                  return (
                    <tr key={rep.public_id}>
                      <td className="mono">{rep.public_id}</td>
                      <td>{rep.setter_username}</td>
                      <td>{rep.status}</td>
                      <td>
                        <span className={`badge ${isFlagged ? "badge-rejected" : "badge-approved"}`}>
                          {rep.duplicate_flag_status}
                        </span>
                      </td>
                      <td>
                        {rep.status === "PENDING" ? (
                          <div style={{ display: "flex", flexDirection: "column", gap: "0.4rem" }}>
                            <input
                              placeholder="Written review reason..."
                              value={reasonInput}
                              onChange={(e) => setReasonInput(e.target.value)}
                            />
                            <div className="actions-row">
                              {isFlagged && (
                                <button
                                  type="button"
                                  className="btn btn-sm"
                                  disabled={busy}
                                  onClick={() =>
                                    void runWithStepup(rep.public_id, async (tok) => {
                                      await clearDuplicateFlagOnReplacement(
                                        rep.public_id,
                                        reasonInput,
                                        tok
                                      );
                                      setFeedback("Derivative flag cleared after human review.");
                                    })
                                  }
                                >
                                  {rTok ? "Clear Duplicate Flag" : "Step-Up & Clear Flag"}
                                </button>
                              )}
                              <button
                                type="button"
                                className="btn btn-sm btn-primary"
                                disabled={busy || isFlagged}
                                title={
                                  isFlagged
                                    ? "Clear unreviewed duplicate flag before approval"
                                    : undefined
                                }
                                onClick={() =>
                                  void runWithStepup(rep.public_id, async (tok) => {
                                    await approveCompromisedReplacement(rep.public_id, reasonInput, tok);
                                    setFeedback(
                                      "Replacement approved; original question moved to PERMANENTLY_BLOCKED."
                                    );
                                  })
                                }
                              >
                                {rTok ? "Approve Replacement" : "Step-Up & Approve"}
                              </button>
                              <button
                                type="button"
                                className="btn btn-sm"
                                disabled={busy}
                                onClick={() =>
                                  void runWithStepup(rep.public_id, async (tok) => {
                                    await rejectCompromisedReplacement(rep.public_id, reasonInput, tok);
                                    setFeedback("Replacement rejected with written reason.");
                                  })
                                }
                              >
                                {rTok ? "Reject" : "Step-Up & Reject"}
                              </button>
                            </div>
                          </div>
                        ) : (
                          <span>{rep.replacement_approval_reason ?? rep.rejection_reason ?? "Reviewed"}</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Security Status History & Audit */}
      <section className="panel" aria-label="Security History and Evidence">
        <div className="panel-header">
          <h3 className="panel-title">
            Append-Only Security History ({detail.status_history.length}) &amp; Evidence Refs (
            {detail.evidence_references.length})
          </h3>
        </div>
        <div className="table-wrap" style={{ marginBottom: "1rem" }}>
          <table>
            <thead>
              <tr>
                <th>From</th>
                <th>To</th>
                <th>Actor</th>
                <th>Reason</th>
                <th>Time</th>
              </tr>
            </thead>
            <tbody>
              {detail.status_history.map((h) => (
                <tr key={h.public_id}>
                  <td>{h.previous_status}</td>
                  <td>
                    <strong>{h.new_status}</strong>
                  </td>
                  <td>{h.actor_username}</td>
                  <td>{h.reason}</td>
                  <td>{new Date(h.created_at).toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {detail.investigations.length > 0 && (
          <p className="page-subtitle">
            Linked Investigations:{" "}
            {detail.investigations.map((inv, idx) => (
              <span key={String(inv.public_id)}>
                {idx > 0 ? ", " : ""}
                <Link to={`/admin/investigations/${String(inv.public_id)}`}>
                  {String(inv.case_reference)} ({String(inv.status)})
                </Link>
              </span>
            ))}
          </p>
        )}
      </section>
    </div>
  );
}
