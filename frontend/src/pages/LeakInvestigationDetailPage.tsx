import { useEffect, useState, type ChangeEvent, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import {
  addInvestigationNote,
  ApiError,
  confirmLeakOnCase,
  detectQuestionLeak,
  fetchInvestigationCaseDetail,
  getInvestigationEvidenceDownloadUrl,
  transitionInvestigationCase,
  uploadInvestigationEvidence,
} from "../api/client";
import type {
  ConfirmLeakResponse,
  EvidenceType,
  InvestigationConfidence,
  InvestigationStatus,
  LeakInvestigationDetail,
  StepupIssueResponse,
} from "../api/types";
import { AdminStepupModal, EditTokenCountdown } from "../components/AdminStepupModal";

const ALLOWED_TRANSITIONS: Record<InvestigationStatus, InvestigationStatus[]> = {
  NEW: ["UNDER_INVESTIGATION", "FALSE_ALARM"],
  NEEDS_INVESTIGATION: ["UNDER_INVESTIGATION", "FALSE_ALARM"],
  UNDER_INVESTIGATION: ["SUSPECTED_SOURCE_IDENTIFIED", "INSUFFICIENT_EVIDENCE", "FALSE_ALARM"],
  SUSPECTED_SOURCE_IDENTIFIED: ["RESOLVED", "UNDER_INVESTIGATION"],
  INSUFFICIENT_EVIDENCE: ["RESOLVED", "UNDER_INVESTIGATION"],
  FALSE_ALARM: ["UNDER_INVESTIGATION"],
  RESOLVED: ["UNDER_INVESTIGATION"],
};

const STEPUP_TARGETS = new Set<InvestigationStatus>([
  "FALSE_ALARM",
  "SUSPECTED_SOURCE_IDENTIFIED",
  "RESOLVED",
]);

function readFileAsBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("Failed to read file"));
    reader.onload = () => {
      const res = typeof reader.result === "string" ? reader.result : "";
      const comma = res.indexOf(",");
      resolve(comma >= 0 ? res.slice(comma + 1) : res);
    };
    reader.readAsDataURL(file);
  });
}

export function LeakInvestigationDetailPage() {
  const { casePublicId } = useParams<{ casePublicId: string }>();
  const [detail, setDetail] = useState<LeakInvestigationDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);

  // Scoped re-detection
  const [suspectedText, setSuspectedText] = useState("");
  const [opt1, setOpt1] = useState("");
  const [opt2, setOpt2] = useState("");
  const [opt3, setOpt3] = useState("");
  const [opt4, setOpt4] = useState("");
  const [detectBusy, setDetectBusy] = useState(false);

  // Evidence upload state
  const [evType, setEvType] = useState<EvidenceType>("EXTERNAL_REFERENCE");
  const [evTitle, setEvTitle] = useState("");
  const [evUrl, setEvUrl] = useState("");
  const [evText, setEvText] = useState("");
  const [evFile, setEvFile] = useState<File | null>(null);
  const [evBusy, setEvBusy] = useState(false);

  // Note state
  const [noteKind, setNoteKind] = useState<"GENERAL" | "SUPPORTING" | "CONTRADICTING" | "FINDING">(
    "FINDING"
  );
  const [noteBody, setNoteBody] = useState("");
  const [noteConfidence, setNoteConfidence] = useState<InvestigationConfidence | "">("");
  const [noteBusy, setNoteBusy] = useState(false);

  // Status workflow state + Step-up
  const [targetStatus, setTargetStatus] = useState<InvestigationStatus | "">("");
  const [reason, setReason] = useState("");
  const [confidence, setConfidence] = useState<InvestigationConfidence | "">("");
  const [suspectedSource, setSuspectedSource] = useState("");
  const [stepupToken, setStepupToken] = useState<StepupIssueResponse | null>(null);
  const [showStepupModal, setShowStepupModal] = useState(false);
  const [transBusy, setTransBusy] = useState(false);

  // Confirm Leak & Quarantine state
  const [confirmDisposition, setConfirmDisposition] = useState<"QUARANTINED" | "PERMANENTLY_BLOCKED">(
    "QUARANTINED"
  );
  const [confirmReason, setConfirmReason] = useState("");
  const [confirmBusy, setConfirmBusy] = useState(false);
  const [confirmResult, setConfirmResult] = useState<ConfirmLeakResponse | null>(null);

  async function loadDetail() {
    if (!casePublicId) return;
    setLoading(true);
    setError(null);
    try {
      const data = await fetchInvestigationCaseDetail(casePublicId);
      setDetail(data);
      const nexts = ALLOWED_TRANSITIONS[data.status] ?? [];
      setTargetStatus(nexts[0] ?? "");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load investigation case");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void loadDetail();
  }, [casePublicId]);

  const handleRunCaseDetection = async (e: FormEvent) => {
    e.preventDefault();
    if (!casePublicId) return;
    setDetectBusy(true);
    setError(null);
    setFeedback(null);
    try {
      const opts = [opt1, opt2, opt3, opt4].map((v) => v.trim()).filter(Boolean);
      const res = await detectQuestionLeak({
        case_public_id: casePublicId,
        suspected_text: suspectedText,
        suspected_options: opts,
      });
      setFeedback(`Analysis completed with ${res.matches.length} candidate match(es).`);
      setSuspectedText("");
      await loadDetail();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to run case detection");
    } finally {
      setDetectBusy(false);
    }
  };

  const handleUploadEvidence = async (e: FormEvent) => {
    e.preventDefault();
    if (!casePublicId) return;
    setEvBusy(true);
    setError(null);
    setFeedback(null);
    try {
      let content_b64: string | undefined;
      let filename: string | undefined;
      if ((evType === "SCREENSHOT" || evType === "DOCUMENT") && evFile) {
        content_b64 = await readFileAsBase64(evFile);
        filename = evFile.name;
      }
      await uploadInvestigationEvidence(casePublicId, {
        evidence_type: evType,
        title: evTitle,
        ...(filename ? { filename, content_b64 } : {}),
        ...(evType === "SUSPECTED_TEXT" || evType === "NOTE" ? { text_content: evText } : {}),
        ...(evType === "EXTERNAL_REFERENCE" ? { external_url: evUrl } : {}),
      });
      setEvTitle("");
      setEvUrl("");
      setEvText("");
      setEvFile(null);
      setFeedback("Encrypted evidence item appended and SHA-256 recorded.");
      await loadDetail();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Evidence upload failed");
    } finally {
      setEvBusy(false);
    }
  };

  const handleAddNote = async (e: FormEvent) => {
    e.preventDefault();
    if (!casePublicId) return;
    setNoteBusy(true);
    setError(null);
    setFeedback(null);
    try {
      await addInvestigationNote(casePublicId, {
        note_kind: noteKind,
        body: noteBody,
        ...(noteConfidence ? { confidence: noteConfidence } : {}),
      });
      setNoteBody("");
      setFeedback("Investigation note recorded.");
      await loadDetail();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to record note");
    } finally {
      setNoteBusy(false);
    }
  };

  const handleTransitionSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!casePublicId || !targetStatus) return;
    const needsStepup = STEPUP_TARGETS.has(targetStatus);
    if (needsStepup && !stepupToken) {
      setShowStepupModal(true);
      return;
    }
    setTransBusy(true);
    setError(null);
    setFeedback(null);
    try {
      const updated = await transitionInvestigationCase(
        casePublicId,
        {
          target_status: targetStatus,
          ...(reason.trim() ? { reason: reason.trim() } : {}),
          ...(confidence ? { confidence } : {}),
          ...(suspectedSource.trim() ? { suspected_source: suspectedSource.trim() } : {}),
        },
        stepupToken?.edit_token
      );
      setDetail(updated);
      setReason("");
      setFeedback(
        `Status updated to ${updated.status}. Note: locked papers remain locked until explicit Admin replacement approval or false-alarm paper unlock.`
      );
      const nexts = ALLOWED_TRANSITIONS[updated.status] ?? [];
      setTargetStatus(nexts[0] ?? "");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Status transition failed");
    } finally {
      setTransBusy(false);
    }
  };

  const handleConfirmLeakSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!casePublicId) return;
    if (!stepupToken) {
      setShowStepupModal(true);
      return;
    }
    setConfirmBusy(true);
    setError(null);
    setFeedback(null);
    try {
      const res = await confirmLeakOnCase(
        casePublicId,
        {
          disposition: confirmDisposition,
          reason: confirmReason.trim(),
        },
        stepupToken.edit_token
      );
      setConfirmResult(res);
      setConfirmReason("");
      setFeedback(
        `Leak confirmed (${res.security_status}) for question ${res.question_public_id}. Quarantine prevents future generation only; external copies cannot be recalled.`
      );
      await loadDetail();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Leak confirmation failed");
    } finally {
      setConfirmBusy(false);
    }
  };

  if (loading) return <div className="panel">Loading investigation case...</div>;
  if (!detail) {
    return (
      <div className="panel">
        <p className="alert alert-error">{error ?? "Case not found"}</p>
        <Link to="/admin/investigations">Back to Leak Investigations</Link>
      </div>
    );
  }

  const nextStatuses = ALLOWED_TRANSITIONS[detail.status] ?? [];

  return (
    <div>
      <header className="page-header">
        <div>
          <h2 className="page-title">
            Incident {detail.case_reference} — <span className="badge badge-pending">{detail.status}</span>
          </h2>
          <p className="page-subtitle">
            {detail.disclaimer}. Investigative findings never auto-unlock locked papers or prove individual guilt.
          </p>
        </div>
        <Link to="/admin/investigations" className="btn-secondary">
          All Cases
        </Link>
      </header>

      {error && <div className="alert alert-error">{error}</div>}
      {feedback && <div className="alert alert-success">{feedback}</div>}

      {showStepupModal && (
        <AdminStepupModal
          open={true}
          title={`Step-Up Required for Investigation Action (${detail.case_reference})`}
          scopeType="INVESTIGATION"
          targetRef={detail.public_id}
          onClose={() => setShowStepupModal(false)}
          onSuccess={(tok) => {
            setStepupToken(tok);
            setShowStepupModal(false);
          }}
        />
      )}

      {/* Part 1: Incident Summary */}
      <section className="panel" aria-label="Incident Summary">
        <div className="panel-header">
          <h3 className="panel-title">1. Incident Info (Confirmed Facts)</h3>
          {stepupToken && (
            <EditTokenCountdown
              expiresAt={stepupToken.expires_at}
              onExpired={() => setStepupToken(null)}
            />
          )}
        </div>
        <div className="metric-grid">
          <div>
            <strong>Case Ref:</strong> <span className="mono">{detail.case_reference}</span>
          </div>
          <div>
            <strong>Opened Via:</strong> {detail.opened_via}
          </div>
          <div>
            <strong>Question Ref:</strong>{" "}
            <span className="mono">{detail.primary_question_public_id ?? "NOT LINKED"}</span>
          </div>
          <div>
            <strong>Paper / Lock State:</strong>{" "}
            <span className="mono">{detail.primary_paper_public_id ?? "—"}</span> (
            {detail.paper_lock_status ?? "—"})
          </div>
          <div>
            <strong>Tripwire Reporter:</strong> {detail.reporter_username ?? "None"}{" "}
            {detail.reporter_role ? `(${detail.reporter_role})` : ""}
          </div>
          <div>
            <strong>Confidence:</strong> {detail.confidence ?? "UNSET"}
          </div>
        </div>
      </section>

      {/* Part 2: Provenance */}
      <section className="panel" aria-label="Question Provenance">
        <div className="panel-header">
          <h3 className="panel-title">2. Confirmed Provenance &amp; Custody History</h3>
        </div>
        {!detail.provenance ? (
          <p className="page-subtitle">No primary question linked yet; run detection below to link a question.</p>
        ) : (
          <div>
            <div className="metric-grid" style={{ marginBottom: "1rem" }}>
              <div className="metric-card">
                <div className="metric-label">Creator (Separate)</div>
                <strong>{detail.provenance.creator.username}</strong>
                <div className="page-subtitle">
                  Via: {detail.provenance.creator.created_via ?? "NOT AVAILABLE"}
                </div>
              </div>
              <div className="metric-card">
                <div className="metric-label">Last Editor (Separate)</div>
                <strong>{detail.provenance.last_editor.username}</strong>
                <div className="page-subtitle">
                  Via: {detail.provenance.last_editor.created_via ?? "NOT AVAILABLE"}
                </div>
              </div>
              <div className="metric-card">
                <div className="metric-label">Approver (Separate)</div>
                <strong>{detail.provenance.approver.username}</strong>
                <div className="page-subtitle">
                  Status: {detail.provenance.approver.status}
                </div>
              </div>
              <div className="metric-card">
                <div className="metric-label">Candidate Recipients</div>
                <strong>{detail.provenance.candidate_recipients.length} variant record(s)</strong>
                <div className="page-subtitle">Permutations only; wording variants do not exist</div>
              </div>
            </div>

            {detail.provenance.version_history.length === 0 ? (
              <p className="page-subtitle">Version history: NOT AVAILABLE (legacy pre-Task 5 question).</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Version</th>
                      <th>Action</th>
                      <th>Author</th>
                      <th>Via</th>
                      <th>Normalized Text SHA-256</th>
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
          </div>
        )}
      </section>

      {/* Part 3: Source Analysis (Suspected, not proven) */}
      <section className="panel security-zone" aria-label="Suspected Source Analysis">
        <div className="panel-header">
          <div>
            <h3 className="panel-title">3. Source Analysis (Suspected, not proven)</h3>
            <p className="page-subtitle">
              Similarity scores and candidate permutation indicators narrow down investigation scope (4! = 24
              permutations per question). They are NOT proof of wrongdoing.
            </p>
          </div>
        </div>

        <form onSubmit={handleRunCaseDetection} className="form-grid" style={{ marginBottom: "1rem" }}>
          <label className="field-block" style={{ gridColumn: "1 / -1" }}>
            <span>Analyze Additional Suspected Text Against Question Bank</span>
            <textarea
              required
              minLength={5}
              rows={2}
              value={suspectedText}
              onChange={(e) => setSuspectedText(e.target.value)}
              placeholder="Paste suspected leaked stem text..."
            />
          </label>
          <input value={opt1} onChange={(e) => setOpt1(e.target.value)} placeholder="Option 1 (optional)" />
          <input value={opt2} onChange={(e) => setOpt2(e.target.value)} placeholder="Option 2 (optional)" />
          <input value={opt3} onChange={(e) => setOpt3(e.target.value)} placeholder="Option 3 (optional)" />
          <input value={opt4} onChange={(e) => setOpt4(e.target.value)} placeholder="Option 4 (optional)" />
          <button type="submit" className="btn-primary" disabled={detectBusy}>
            {detectBusy ? "Running..." : "Analyze Within Case"}
          </button>
        </form>

        {detail.matches.length === 0 ? (
          <p className="page-subtitle">No detection matches recorded yet on this case.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Question</th>
                  <th>Method</th>
                  <th>Score</th>
                  <th>Version Fingerprint</th>
                  <th>Label &amp; Variant Ratio</th>
                </tr>
              </thead>
              <tbody>
                {detail.matches.map((m) => (
                  <tr key={m.public_id}>
                    <td className="mono">{m.question_public_id}</td>
                    <td>{m.match_method}</td>
                    <td>{(m.similarity_score * 100).toFixed(1)}%</td>
                    <td>
                      {m.version_number !== null ? `v${m.version_number}` : m.version_fingerprint_status}
                    </td>
                    <td>
                      <span className="badge badge-rejected">{m.indicator_label}</span>{" "}
                      <strong>{m.disclaimer}</strong>
                      {m.candidate_pool_count !== null && (
                        <div>
                          <small>
                            Matched {m.candidate_match_count ?? 0} of {m.candidate_pool_count} candidate(s) —{" "}
                            {m.weak_indicator_note}
                          </small>
                        </div>
                      )}
                      {m.matched_candidates.length > 0 && (
                        <div>
                          <small className="mono">
                            {m.matched_candidates
                              .map((c) => `${c.roll_number}@${c.centre_code} [${c.label}]`)
                              .join(", ")}
                          </small>
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Part 4: Related Security Events */}
      <section className="panel" aria-label="Security Audit Events">
        <div className="panel-header">
          <h3 className="panel-title">4. Related Audit &amp; Security Events ({detail.security_events.length})</h3>
        </div>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Event</th>
                <th>Actor</th>
                <th>Target</th>
                <th>Time</th>
              </tr>
            </thead>
            <tbody>
              {detail.security_events.slice(0, 15).map((ev, idx) => (
                <tr key={idx}>
                  <td>
                    <span className="badge badge-pending">{String(ev.event_type)}</span>
                  </td>
                  <td>{String(ev.actor_username)}</td>
                  <td className="mono">
                    {String(ev.target_type)}:{String(ev.target_ref)}
                  </td>
                  <td>{new Date(String(ev.created_at)).toLocaleString()}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* Part 5: Evidence Vault, Notes & Status Workflow */}
      <section className="panel" aria-label="Evidence Vault Notes and Status Workflow">
        <div className="panel-header">
          <h3 className="panel-title">5. Encrypted Evidence, Investigator Notes &amp; Workflow</h3>
        </div>

        <form onSubmit={handleUploadEvidence} className="form-grid" style={{ marginBottom: "1.25rem" }}>
          <label className="field-block">
            <span>Evidence Type</span>
            <select value={evType} onChange={(e) => setEvType(e.target.value as EvidenceType)}>
              <option value="EXTERNAL_REFERENCE">EXTERNAL_REFERENCE (URL text only)</option>
              <option value="SCREENSHOT">SCREENSHOT (.png / .jpg)</option>
              <option value="DOCUMENT">DOCUMENT (.pdf / .txt)</option>
              <option value="SUSPECTED_TEXT">SUSPECTED_TEXT</option>
              <option value="NOTE">NOTE</option>
            </select>
          </label>
          <label className="field-block">
            <span>Title *</span>
            <input required minLength={2} value={evTitle} onChange={(e) => setEvTitle(e.target.value)} />
          </label>
          {evType === "EXTERNAL_REFERENCE" && (
            <label className="field-block">
              <span>External URL (never fetched by server) *</span>
              <input required value={evUrl} onChange={(e) => setEvUrl(e.target.value)} placeholder="Reference URL (never fetched by server)" />
            </label>
          )}
          {(evType === "SCREENSHOT" || evType === "DOCUMENT") && (
            <label className="field-block">
              <span>File (max 10 MB, encrypted at rest) *</span>
              <input
                required
                type="file"
                onChange={(e: ChangeEvent<HTMLInputElement>) =>
                  setEvFile(e.target.files?.[0] ?? null)
                }
              />
            </label>
          )}
          {(evType === "SUSPECTED_TEXT" || evType === "NOTE") && (
            <label className="field-block" style={{ gridColumn: "1 / -1" }}>
              <span>Evidence Content *</span>
              <textarea required value={evText} onChange={(e) => setEvText(e.target.value)} rows={2} />
            </label>
          )}
          <div>
            <button type="submit" className="btn-primary" disabled={evBusy}>
              {evBusy ? "Encrypting..." : "Append Encrypted Evidence"}
            </button>
          </div>
        </form>

        <div className="table-wrap" style={{ marginBottom: "1.25rem" }}>
          <table>
            <thead>
              <tr>
                <th>Title</th>
                <th>Type</th>
                <th>SHA-256</th>
                <th>Encrypted</th>
                <th>Uploaded By</th>
                <th>Download</th>
              </tr>
            </thead>
            <tbody>
              {detail.evidence.map((e) => (
                <tr key={e.public_id}>
                  <td>{e.title}</td>
                  <td>{e.evidence_type}</td>
                  <td className="mono">{e.sha256_hex.slice(0, 16)}...</td>
                  <td>{e.encrypted_at_rest ? "AES-256-GCM" : "Metadata"}</td>
                  <td>{e.uploaded_by_username}</td>
                  <td>
                    {e.encrypted_at_rest ? (
                      <a
                        href={getInvestigationEvidenceDownloadUrl(detail.public_id, e.public_id)}
                        target="_blank"
                        rel="noreferrer"
                      >
                        Download
                      </a>
                    ) : (
                      <span className="mono">{e.external_url ?? "—"}</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <form onSubmit={handleAddNote} className="form-grid" style={{ marginBottom: "1.25rem" }}>
          <label className="field-block">
            <span>Note Kind</span>
            <select
              value={noteKind}
              onChange={(e) =>
                setNoteKind(e.target.value as "GENERAL" | "SUPPORTING" | "CONTRADICTING" | "FINDING")
              }
            >
              <option value="FINDING">FINDING</option>
              <option value="SUPPORTING">SUPPORTING</option>
              <option value="CONTRADICTING">CONTRADICTING</option>
              <option value="GENERAL">GENERAL</option>
            </select>
          </label>
          <label className="field-block">
            <span>Confidence Update</span>
            <select
              value={noteConfidence}
              onChange={(e) => setNoteConfidence(e.target.value as InvestigationConfidence | "")}
            >
              <option value="">No change</option>
              <option value="LOW">LOW</option>
              <option value="MEDIUM">MEDIUM</option>
              <option value="HIGH">HIGH</option>
            </select>
          </label>
          <label className="field-block" style={{ gridColumn: "1 / -1" }}>
            <span>Append Investigator Note *</span>
            <textarea required minLength={3} value={noteBody} onChange={(e) => setNoteBody(e.target.value)} rows={2} />
          </label>
          <div>
            <button type="submit" className="btn-secondary" disabled={noteBusy}>
              {noteBusy ? "Saving..." : "Record Note"}
            </button>
          </div>
        </form>

        <form onSubmit={handleTransitionSubmit} className="form-grid">
          <label className="field-block">
            <span>Transition Case Status</span>
            <select
              value={targetStatus}
              onChange={(e) => setTargetStatus(e.target.value as InvestigationStatus)}
            >
              {nextStatuses.map((s) => (
                <option key={s} value={s}>
                  {s} {STEPUP_TARGETS.has(s) ? "(Requires Admin Step-Up)" : ""}
                </option>
              ))}
            </select>
          </label>
          <label className="field-block">
            <span>Confidence</span>
            <select
              value={confidence}
              onChange={(e) => setConfidence(e.target.value as InvestigationConfidence | "")}
            >
              <option value="">Keep current</option>
              <option value="LOW">LOW</option>
              <option value="MEDIUM">MEDIUM</option>
              <option value="HIGH">HIGH</option>
            </select>
          </label>
          <label className="field-block">
            <span>Suspected Source Indicator (optional)</span>
            <input
              value={suspectedSource}
              onChange={(e) => setSuspectedSource(e.target.value)}
              placeholder="Investigative lead only"
            />
          </label>
          <label className="field-block" style={{ gridColumn: "1 / -1" }}>
            <span>Written Reason (required for outcomes/reopen)</span>
            <input
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              placeholder="Document supporting/contradicting rationale..."
            />
          </label>
          <div>
            <button type="submit" className="btn-primary" disabled={transBusy || !targetStatus}>
              {transBusy
                ? "Updating..."
                : targetStatus && STEPUP_TARGETS.has(targetStatus) && !stepupToken
                  ? "Verify Admin Step-Up & Update Status"
                  : "Apply Status Transition"}
            </button>
          </div>
        </form>

        {(detail.status === "UNDER_INVESTIGATION" ||
          detail.status === "SUSPECTED_SOURCE_IDENTIFIED") &&
          detail.primary_question_public_id && (
            <div className="security-zone" style={{ marginTop: "1.5rem", padding: "1rem" }}>
              <h4 className="panel-title">Confirm Leak &amp; Quarantine Question (CONFIRM_LEAK)</h4>
              <p className="page-subtitle">
                Requires Admin Step-Up and mandatory written reason. Blocks future paper generation and revokes
                unreleased packages, but cannot recall copies already downloaded or photographed.
              </p>
              <form onSubmit={handleConfirmLeakSubmit} className="form-grid">
                <label className="field-block">
                  <span>Disposition</span>
                  <select
                    value={confirmDisposition}
                    onChange={(e) =>
                      setConfirmDisposition(e.target.value as "QUARANTINED" | "PERMANENTLY_BLOCKED")
                    }
                  >
                    <option value="QUARANTINED">QUARANTINED</option>
                    <option value="PERMANENTLY_BLOCKED">PERMANENTLY_BLOCKED (Permanent)</option>
                  </select>
                </label>
                <label className="field-block" style={{ gridColumn: "1 / -1" }}>
                  <span>Written Confirmation Reason *</span>
                  <input
                    required
                    minLength={5}
                    value={confirmReason}
                    onChange={(e) => setConfirmReason(e.target.value)}
                    placeholder="Document confirmed compromise basis..."
                  />
                </label>
                <div>
                  <button type="submit" className="btn-primary" disabled={confirmBusy}>
                    {confirmBusy
                      ? "Confirming..."
                      : stepupToken
                        ? "Confirm Leak & Quarantine"
                        : "Verify Admin Step-Up to Confirm Leak"}
                  </button>
                </div>
              </form>
              {confirmResult && (
                <div className="alert alert-success" style={{ marginTop: "0.75rem" }}>
                  <strong>{confirmResult.security_status}</strong> applied to{" "}
                  <Link to={`/admin/compromised-questions/${confirmResult.question_public_id}`}>
                    {confirmResult.question_public_id}
                  </Link>{" "}
                  ({confirmResult.affected_papers.length} affected paper(s) recorded).
                </div>
              )}
            </div>
          )}
      </section>
    </div>
  );
}
