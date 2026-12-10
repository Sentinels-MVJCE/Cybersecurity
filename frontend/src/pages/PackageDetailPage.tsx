import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  ApiError,
  checkAssignmentReadiness,
  fetchAssignmentPackageVersions,
  fetchPackageDetail,
  generateExamPackage,
  resumePackageDownload,
  revokeExamPackage,
  startPackageDownload,
  verifyExamPackage,
} from "../api/client";
import type {
  ExamPackageDetail,
  PackageReadiness,
  PackageVerification,
} from "../api/types";
import { PackageStatusBadge, ReadinessStatusBadge } from "../components/StatusBadge";

export function PackageDetailPage() {
  const { packagePublicId = "" } = useParams<{ packagePublicId: string }>();
  const navigate = useNavigate();

  const [pkg, setPkg] = useState<ExamPackageDetail | null>(null);
  const [versions, setVersions] = useState<ExamPackageDetail[]>([]);
  const [verification, setVerification] = useState<PackageVerification | null>(null);
  const [readiness, setReadiness] = useState<PackageReadiness | null>(null);

  const [regenReason, setRegenReason] = useState("");
  const [revokeReason, setRevokeReason] = useState("");
  const [confirmRevoke, setConfirmRevoke] = useState(false);

  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const detail = await fetchPackageDetail(packagePublicId);
      setPkg(detail);
      setVerification(detail.latest_verification);
      setReadiness(detail.latest_readiness);
      const verList = await fetchAssignmentPackageVersions(detail.assignment_public_id);
      setVersions(verList);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load package details");
    } finally {
      setLoading(false);
    }
  }, [packagePublicId]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleStartDownload = async () => {
    if (!pkg) return;
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const dl = await startPackageDownload(pkg.public_id);
      setNotice(
        dl.status === "COMPLETED"
          ? `Package copied & chunk-verified in centre store (${dl.bytes_downloaded} bytes).`
          : `Download status: ${dl.status} (${dl.progress_percent}%).`
      );
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to download package");
    } finally {
      setBusy(false);
    }
  };

  const handleResumeDownload = async () => {
    if (!pkg) return;
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const dl = await resumePackageDownload(pkg.public_id);
      setNotice(`Download resumed: ${dl.status} (${dl.progress_percent}%).`);
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to resume download");
    } finally {
      setBusy(false);
    }
  };

  const handleVerify = async () => {
    if (!pkg) return;
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const ver = await verifyExamPackage(pkg.public_id, "centre");
      setVerification(ver);
      setNotice(
        ver.overall_status === "PASS"
          ? "Verification PASSED (Ed25519 signature, SHA-256 hashes, AAD & binding verified)."
          : `Verification FAILED: ${ver.failure_reason ?? "Check details below."}`
      );
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Verification request failed");
    } finally {
      setBusy(false);
    }
  };

  const handleReadinessCheck = async () => {
    if (!pkg) return;
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const rc = await checkAssignmentReadiness(pkg.assignment_public_id);
      setReadiness(rc);
      setNotice(
        rc.status === "READY_FOR_OFFLINE_EXAM"
          ? "Assignment is READY_FOR_OFFLINE_EXAM."
          : "Assignment is NOT_READY — review failed checklist items."
      );
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Readiness check failed");
    } finally {
      setBusy(false);
    }
  };

  const handleForceRegenerate = async (e: FormEvent) => {
    e.preventDefault();
    if (!pkg) return;
    if (regenReason.trim().length < 3) {
      setError("Provide a reason (>= 3 characters) to regenerate & supersede.");
      return;
    }
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const nextPkg = await generateExamPackage({
        assignment_public_id: pkg.assignment_public_id,
        force_regenerate: true,
        regenerate_reason: regenReason.trim(),
      });
      setRegenReason("");
      setNotice(`Generated v${nextPkg.version} and superseded v${pkg.version}.`);
      navigate(`/admin/packages/${nextPkg.public_id}`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Regeneration failed");
    } finally {
      setBusy(false);
    }
  };

  const handleRevoke = async (e: FormEvent) => {
    e.preventDefault();
    if (!pkg) return;
    if (revokeReason.trim().length < 3) {
      setError("Revocation requires a reason of at least 3 characters.");
      return;
    }
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      await revokeExamPackage(pkg.public_id, revokeReason.trim());
      setConfirmRevoke(false);
      setRevokeReason("");
      setNotice(`Package v${pkg.version} revoked and readiness checks invalidated.`);
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Revocation failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <h2 className="page-title">
            {pkg
              ? `${pkg.session_title} — ${pkg.centre_code} (v${pkg.version})`
              : "Package Detail"}
          </h2>
          <p className="page-subtitle">
            {pkg
              ? `${pkg.centre_name} • Exam Date ${pkg.exam_date} • Paper #${pkg.paper_index ?? "?"} • SEP3B v${pkg.format_version}`
              : "Inspect package integrity, centre download progress, verification, and offline readiness."}
          </p>
        </div>
        <div className="actions-row">
          {pkg && (
            <Link
              to={`/admin/secure-release?assignment=${encodeURIComponent(pkg.assignment_public_id)}`}
              className="btn btn-primary"
            >
              Secure Release Workflow
            </Link>
          )}
          <Link to="/admin/packages" className="btn">
            Back to Packages
          </Link>
        </div>
      </div>

      {error && (
        <div className="alert alert-error" role="alert">
          {error}
        </div>
      )}
      {notice && (
        <div className="alert alert-success" role="status">
          {notice}
        </div>
      )}

      {loading ? (
        <div className="panel">Loading encrypted package details...</div>
      ) : !pkg ? (
        <div className="panel">Exam package not found.</div>
      ) : (
        <>
          <div className="panel">
            <div className="panel-header">
              <h3 className="panel-title">Package Metadata & Fingerprints</h3>
              <div className="actions-row">
                <PackageStatusBadge status={pkg.status} />
                {pkg.is_current && <span className="badge badge-approved">CURRENT</span>}
              </div>
            </div>

            <div className="table-wrap">
              <table>
                <tbody>
                  <tr>
                    <th>Exam & Centre</th>
                    <td>
                      {pkg.session_title} —{" "}
                      <span className="mono">{pkg.centre_code}</span> ({pkg.centre_name})
                    </td>
                  </tr>
                  <tr>
                    <th>Paper & Version</th>
                    <td className="mono">
                      Paper #{pkg.paper_index ?? "?"} • Package v{pkg.version} (SEP3B v
                      {pkg.format_version})
                    </td>
                  </tr>
                  <tr>
                    <th>Size & Chunking</th>
                    <td className="mono">
                      {pkg.size_bytes} bytes (chunk size {pkg.chunk_size} bytes)
                    </td>
                  </tr>
                  <tr>
                    <th>Signing Key / Recipient</th>
                    <td className="mono">
                      {pkg.signing_key_id ?? "—"} / {pkg.recipient_key_ref ?? "—"}
                    </td>
                  </tr>
                  <tr>
                    <th>Manifest SHA-256</th>
                    <td className="mono">
                      {pkg.manifest_sha256_prefix ? `${pkg.manifest_sha256_prefix}...` : "—"}
                    </td>
                  </tr>
                  <tr>
                    <th>Content SHA-256</th>
                    <td className="mono">
                      {pkg.content_sha256_prefix ? `${pkg.content_sha256_prefix}...` : "—"}
                    </td>
                  </tr>
                  <tr>
                    <th>Created</th>
                    <td className="mono">
                      {pkg.created_at} by {pkg.created_by_username}
                    </td>
                  </tr>
                  {pkg.revoke_reason && (
                    <tr>
                      <th>Revocation</th>
                      <td>
                        <span className="badge badge-rejected">{pkg.revoke_reason}</span> (by{" "}
                        {pkg.revoked_by_username} at {pkg.revoked_at})
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>

          {/* Centre Store Download Management */}
          <div className="panel">
            <div className="panel-header">
              <h3 className="panel-title">Centre Package Store Download</h3>
              {pkg.latest_download && (
                <span
                  className={
                    pkg.latest_download.status === "COMPLETED"
                      ? "badge badge-approved"
                      : pkg.latest_download.status === "FAILED"
                        ? "badge badge-rejected"
                        : "badge badge-pending"
                  }
                >
                  {pkg.latest_download.status} ({pkg.latest_download.progress_percent}%)
                </span>
              )}
            </div>

            {pkg.latest_download ? (
              <div className="form-grid" style={{ marginBottom: 12 }}>
                <div>
                  <strong>Progress:</strong>{" "}
                  <span className="mono">
                    {pkg.latest_download.bytes_downloaded} / {pkg.latest_download.total_bytes}{" "}
                    bytes ({pkg.latest_download.verified_chunks} /{" "}
                    {pkg.latest_download.total_chunks} verified chunks)
                  </span>
                </div>
                {pkg.latest_download.centre_storage_path && (
                  <div>
                    <strong>Centre Store Path:</strong>{" "}
                    <span className="mono">{pkg.latest_download.centre_storage_path}</span>
                  </div>
                )}
                {pkg.latest_download.error_detail && (
                  <div className="alert alert-error">{pkg.latest_download.error_detail}</div>
                )}
              </div>
            ) : (
              <p>Package has not been downloaded to the centre package store yet.</p>
            )}

            <div className="actions-row">
              <button
                type="button"
                className="btn btn-primary"
                disabled={
                  busy ||
                  !pkg.is_current ||
                  pkg.status === "REVOKED" ||
                  pkg.status === "SUPERSEDED"
                }
                onClick={() => void handleStartDownload()}
              >
                Download to Centre Store
              </button>
              {pkg.latest_download &&
                (pkg.latest_download.status === "INCOMPLETE" ||
                  pkg.latest_download.status === "FAILED") && (
                  <button
                    type="button"
                    className="btn"
                    disabled={busy || !pkg.is_current}
                    onClick={() => void handleResumeDownload()}
                  >
                    Resume Download
                  </button>
                )}
              <button
                type="button"
                className="btn btn-success"
                disabled={
                  busy ||
                  !pkg.latest_download ||
                  pkg.latest_download.status !== "COMPLETED"
                }
                onClick={() => void handleVerify()}
              >
                Verify Centre Package
              </button>
              <button
                type="button"
                className="btn btn-primary"
                disabled={busy}
                onClick={() => void handleReadinessCheck()}
              >
                Check Offline Readiness
              </button>
            </div>
          </div>

          {/* Verification Results */}
          <div className="panel">
            <div className="panel-header">
              <h3 className="panel-title">Signature & Integrity Verification</h3>
              {verification && (
                <span
                  className={
                    verification.overall_status === "PASS"
                      ? "badge badge-approved"
                      : "badge badge-rejected"
                  }
                >
                  {verification.overall_status} ({verification.verified_at})
                </span>
              )}
            </div>
            {!verification ? (
              <p>No verification run recorded for this package yet.</p>
            ) : (
              <>
                {verification.failure_reason && (
                  <div className="alert alert-error">{verification.failure_reason}</div>
                )}
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Check</th>
                        <th>Result</th>
                        <th>Detail</th>
                        <th>Timestamp</th>
                      </tr>
                    </thead>
                    <tbody>
                      {verification.checks.map((c) => (
                        <tr key={c.name}>
                          <td className="mono">{c.name}</td>
                          <td>
                            <span
                              className={
                                c.status === "PASS"
                                  ? "badge badge-approved"
                                  : c.status === "FAIL"
                                    ? "badge badge-rejected"
                                    : "badge badge-neutral"
                              }
                            >
                              {c.status}
                            </span>
                          </td>
                          <td>{c.detail}</td>
                          <td className="mono">{c.checked_at}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </div>

          {/* Offline Readiness Checklist */}
          <div className="panel">
            <div className="panel-header">
              <h3 className="panel-title">Offline Exam Readiness Checklist</h3>
              {readiness && (
                <ReadinessStatusBadge status={readiness.status} valid={readiness.is_valid} />
              )}
            </div>
            {!readiness ? (
              <p>
                Offline readiness has not been evaluated yet. Download and verify the centre
                package, then run Check Offline Readiness.
              </p>
            ) : (
              <>
                {!readiness.is_valid && readiness.invalidation_reason && (
                  <div className="alert alert-error">
                    Readiness invalidated: {readiness.invalidation_reason}
                  </div>
                )}
                <p className="mono" style={{ color: "var(--text-secondary)" }}>
                  Evaluated at {readiness.checked_at} by {readiness.checked_by_username}
                </p>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Mandatory Requirement</th>
                        <th>Status</th>
                        <th>Detail</th>
                        <th>Timestamp</th>
                      </tr>
                    </thead>
                    <tbody>
                      {readiness.checks.map((c) => (
                        <tr key={c.name}>
                          <td className="mono">{c.name}</td>
                          <td>
                            <span
                              className={
                                c.status === "PASS"
                                  ? "badge badge-approved"
                                  : "badge badge-rejected"
                              }
                            >
                              {c.status}
                            </span>
                          </td>
                          <td>{c.detail}</td>
                          <td className="mono">{c.checked_at}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </div>

          {/* Versioning & Revocation */}
          <div className="panel security-zone">
            <div className="panel-header">
              <h3 className="panel-title">Lifecycle Governance (Regenerate & Revoke)</h3>
            </div>

            {pkg.is_current && pkg.status !== "REVOKED" && pkg.status !== "SUPERSEDED" && (
              <div className="form-grid" style={{ marginBottom: 16 }}>
                <form className="filter-bar" onSubmit={(e) => void handleForceRegenerate(e)}>
                  <div className="field" style={{ flex: 1 }}>
                    <label htmlFor="detail_regen_reason">
                      Force Regenerate & Supersede Reason
                    </label>
                    <input
                      id="detail_regen_reason"
                      className="input"
                      value={regenReason}
                      onChange={(e) => setRegenReason(e.target.value)}
                      placeholder="Explicit reason to supersede current package"
                    />
                  </div>
                  <button type="submit" className="btn" disabled={busy}>
                    Regenerate New Version
                  </button>
                </form>

                {!confirmRevoke ? (
                  <div>
                    <button
                      type="button"
                      className="btn btn-danger"
                      disabled={busy}
                      onClick={() => setConfirmRevoke(true)}
                    >
                      Revoke Package
                    </button>
                  </div>
                ) : (
                  <form className="form-grid" onSubmit={(e) => void handleRevoke(e)}>
                    <div className="alert alert-error">
                      Confirming revocation permanently marks package v{pkg.version} REVOKED
                      and invalidates offline readiness.
                    </div>
                    <div className="field">
                      <label htmlFor="detail_revoke_reason">Revocation Reason (required)</label>
                      <input
                        id="detail_revoke_reason"
                        className="input"
                        value={revokeReason}
                        onChange={(e) => setRevokeReason(e.target.value)}
                        placeholder="Mandatory audit reason for revocation"
                      />
                    </div>
                    <div className="actions-row">
                      <button type="submit" className="btn btn-danger" disabled={busy}>
                        Confirm Revoke Package
                      </button>
                      <button
                        type="button"
                        className="btn"
                        onClick={() => setConfirmRevoke(false)}
                      >
                        Cancel
                      </button>
                    </div>
                  </form>
                )}
              </div>
            )}

            <h4 style={{ marginBottom: 8 }}>Assignment Package Version History</h4>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Version</th>
                    <th>Status</th>
                    <th>Current</th>
                    <th>Manifest Prefix</th>
                    <th>Created</th>
                    <th>Inspect</th>
                  </tr>
                </thead>
                <tbody>
                  {versions.map((v) => (
                    <tr key={v.public_id}>
                      <td className="mono">v{v.version}</td>
                      <td>
                        <PackageStatusBadge status={v.status} />
                      </td>
                      <td className="mono">{v.is_current ? "YES" : "NO"}</td>
                      <td className="mono">
                        {v.manifest_sha256_prefix ? `${v.manifest_sha256_prefix}...` : "—"}
                      </td>
                      <td className="mono">{v.created_at}</td>
                      <td>
                        <Link to={`/admin/packages/${v.public_id}`} className="btn btn-sm">
                          Open
                        </Link>
                      </td>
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
