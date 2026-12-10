import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import {
  ApiError,
  adminDeletePaperQuestion,
  fetchBatchPaperDetail,
  manualLockBatchPaper,
  verifyBatchPaper,
} from "../api/client";
import type {
  BatchPaperDetail,
  ExtendedPaperVerifyResult,
  StepupIssueResponse,
} from "../api/types";
import { AdminPaperStepupPanel } from "../components/AdminPaperStepupPanel";
import { IntegrityBadge } from "../components/StatusBadge";

export function BatchPaperDetailsPage() {
  const { paperPublicId } = useParams<{ paperPublicId: string }>();
  const [paper, setPaper] = useState<BatchPaperDetail | null>(null);
  const [verification, setVerification] =
    useState<ExtendedPaperVerifyResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [verifying, setVerifying] = useState(false);
  const [lockOpen, setLockOpen] = useState(false);
  const [lockReason, setLockReason] = useState("");
  const [lockBusy, setLockBusy] = useState(false);
  const [lockNotice, setLockNotice] = useState<string | null>(null);
  const [stepupToken, setStepupToken] = useState<StepupIssueResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  const reloadBatchPaper = async () => {
    if (!paperPublicId) return;
    const detail = await fetchBatchPaperDetail(paperPublicId);
    setPaper(detail);
  };

  useEffect(() => {
    let active = true;
    async function load() {
      if (!paperPublicId) return;
      setLoading(true);
      setError(null);
      try {
        const detail = await fetchBatchPaperDetail(paperPublicId);
        if (active) setPaper(detail);
      } catch (err) {
        if (active) {
          setError(
            err instanceof ApiError ? err.message : "Failed to load batch paper"
          );
        }
      } finally {
        if (active) setLoading(false);
      }
    }
    void load();
    return () => {
      active = false;
    };
  }, [paperPublicId]);

  const handleVerify = async () => {
    if (!paper) return;
    setVerifying(true);
    setError(null);
    try {
      const res = await verifyBatchPaper(paper.public_id);
      setVerification(res);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Verification failed");
    } finally {
      setVerifying(false);
    }
  };

  const handleManualLock = async () => {
    if (!paper || lockReason.trim().length < 5) {
      setError("Manual paper lock requires a written reason of at least 5 characters.");
      return;
    }
    setLockBusy(true);
    setError(null);
    setLockNotice(null);
    try {
      await manualLockBatchPaper(paper.public_id, lockReason.trim(), `manual-batch-${Date.now()}`);
      setLockOpen(false);
      setLockReason("");
      setLockNotice("Batch paper locked, in-memory handles wiped, and packages revoked.");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to lock paper");
    } finally {
      setLockBusy(false);
    }
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <h2 className="page-title">
            Batch Paper {paper?.paper_index ? `#${paper.paper_index}` : ""}
          </h2>
          <p className="page-subtitle mono">{paperPublicId}</p>
        </div>
        <div className="actions-row">
          <Link to="/admin/papers" className="btn">
            Back to Paper Engine
          </Link>
          <button
            type="button"
            className="btn btn-primary"
            disabled={!paper || verifying}
            onClick={() => void handleVerify()}
          >
            {verifying ? "Verifying..." : "Verify Dual Fingerprints"}
          </button>
          <button
            type="button"
            className="btn btn-danger"
            disabled={!paper}
            onClick={() => setLockOpen((v) => !v)}
          >
            Lock paper
          </button>
        </div>
      </div>

      {lockNotice && (
        <div className="alert alert-success" role="status">
          {lockNotice}
        </div>
      )}

      {lockOpen && (
        <div className="panel security-zone">
          <h3 className="panel-title">Manual Admin Lock — Written Reason Required</h3>
          <div className="filter-bar">
            <input
              aria-label="Manual lock reason"
              className="input"
              style={{ flex: 1 }}
              value={lockReason}
              onChange={(e) => setLockReason(e.target.value)}
              placeholder="Mandatory written reason for locking this paper..."
            />
            <button
              type="button"
              className="btn btn-danger"
              disabled={lockBusy}
              onClick={() => void handleManualLock()}
            >
              {lockBusy ? "Locking..." : "Confirm Lock Paper"}
            </button>
          </div>
        </div>
      )}

      {error && (
        <div className="alert alert-error" role="alert">
          {error}
        </div>
      )}

      {verification && (
        <div
          className={verification.valid ? "alert alert-success" : "alert alert-error"}
          role="status"
        >
          <div className="actions-row" style={{ marginBottom: 8 }}>
            <IntegrityBadge valid={verification.valid} />
            <strong>
              {verification.valid
                ? "Manifest content hash and full paper content hash match live database rows."
                : "Integrity check failed — tampering detected!"}
            </strong>
          </div>
          {verification.reason && <p style={{ margin: "4px 0" }}>{verification.reason}</p>}
          <div className="mono">
            <div>
              Manifest Content Hash (Stored / Recomputed):{" "}
              {verification.manifest_content_hash} /{" "}
              {verification.computed_manifest_content_hash}
            </div>
            <div>
              Paper Content Hash (Stored / Recomputed):{" "}
              {verification.paper_content_hash} /{" "}
              {verification.computed_paper_content_hash}
            </div>
          </div>
        </div>
      )}

      {loading ? (
        <div className="panel">Loading batch paper...</div>
      ) : !paper ? null : (
        <>
          <div className="card-grid">
            <div className="card">
              <div className="card-label">Questions</div>
              <div className="card-value">{paper.questions.length}</div>
            </div>
            <div className="card">
              <div className="card-label">Expected Score (a = -1)</div>
              <div className="card-value mono">
                {paper.expected_scores["-1"]?.toFixed(2) ?? "—"}
              </div>
            </div>
            <div className="card">
              <div className="card-label">Expected Score (a = 0)</div>
              <div className="card-value mono">
                {paper.expected_scores["0"]?.toFixed(2) ?? "—"}
              </div>
            </div>
            <div className="card">
              <div className="card-label">Expected Score (a = +1)</div>
              <div className="card-value mono">
                {paper.expected_scores["+1"]?.toFixed(2) ?? "—"}
              </div>
            </div>
            <div className="card">
              <div className="card-label">Encryption</div>
              <div className="card-value" style={{ fontSize: 16 }}>
                <span
                  className={
                    paper.is_encrypted ? "badge badge-approved" : "badge badge-neutral"
                  }
                >
                  {paper.is_encrypted ? "AES-256-GCM SEALED" : "UNENCRYPTED"}
                </span>
              </div>
            </div>
          </div>

          <div className="panel">
            <h3 className="panel-title" style={{ marginBottom: 12 }}>
              Split Canonical Manifest & Fingerprints
            </h3>
            <p style={{ fontWeight: 600 }}>Manifest Content Hash (SHA-256)</p>
            <div className="code-block">{paper.manifest_content_hash}</div>
            {paper.paper_content_hash && (
              <>
                <p style={{ fontWeight: 600, marginTop: 12 }}>
                  Paper Full Content Hash (SHA-256)
                </p>
                <div className="code-block">{paper.paper_content_hash}</div>
              </>
            )}
            <p style={{ fontWeight: 600, marginTop: 12 }}>
              Hashed Content Block (Deterministic)
            </p>
            <div className="code-block">{paper.manifest_content_json}</div>
            {paper.manifest_metadata_json && (
              <>
                <p style={{ fontWeight: 600, marginTop: 12 }}>
                  Non-Hashed Metadata Block
                </p>
                <div className="code-block">{paper.manifest_metadata_json}</div>
              </>
            )}
          </div>

          <div className="panel">
            <h3 className="panel-title" style={{ marginBottom: 12 }}>
              Ordered Questions ({paper.questions.length})
            </h3>
            <AdminPaperStepupPanel
              paperRef={paper.public_id}
              activeToken={stepupToken}
              onTokenChange={setStepupToken}
              onChanged={reloadBatchPaper}
              onError={setError}
            />
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Pos</th>
                    <th>Topic</th>
                    <th>Difficulty</th>
                    <th>Author / Via</th>
                    <th>Question Text</th>
                    {stepupToken && <th>Actions</th>}
                  </tr>
                </thead>
                <tbody>
                  {paper.questions.map((item) => (
                    <tr key={item.question.public_id}>
                      <td className="mono">{item.position}</td>
                      <td>{item.question.topic_name}</td>
                      <td>
                        <span className="badge badge-neutral">
                          {item.question.difficulty}
                        </span>
                      </td>
                      <td>
                        <div>{item.question.author_username ?? item.question.setter_username}</div>
                        <span className="badge badge-neutral">
                          {item.question.created_via ?? "SETTER"}
                        </span>
                      </td>
                      <td>{item.question.text}</td>
                      {stepupToken && (
                        <td>
                          <button
                            type="button"
                            className="btn btn-sm btn-danger"
                            onClick={() => {
                              void adminDeletePaperQuestion(
                                paper.public_id,
                                item.question.public_id,
                                stepupToken.edit_token
                              )
                                .then(reloadBatchPaper)
                                .catch((err) =>
                                  setError(err instanceof ApiError ? err.message : "Delete failed")
                                );
                            }}
                          >
                            Remove
                          </button>
                        </td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
