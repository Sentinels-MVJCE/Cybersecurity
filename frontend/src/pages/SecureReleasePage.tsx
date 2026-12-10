import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
  ApiError,
  fetchAssignments,
  fetchCentreAuthCodes,
  fetchPackages,
  fetchReleaseForAssignment,
  provisionCentreAuthCode,
  rearmAssignmentRelease,
  revokeAssignmentRelease,
  revokeCentreAuthCode,
  submitReleaseCustodianShare,
  triggerReleaseUnlock,
  validateCentreAuthCode,
} from "../api/client";
import type {
  AssignmentRelease,
  AssignmentSummary,
  CentreAuthCode,
  ExamPackageSummary,
} from "../api/types";
import {
  AssignmentStatusBadge,
  PackageStatusBadge,
  ReadinessStatusBadge,
  ReleaseStatusBadge,
} from "../components/StatusBadge";

export function SecureReleasePage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const initialAssignmentId = searchParams.get("assignment") ?? "";

  const [assignments, setAssignments] = useState<AssignmentSummary[]>([]);
  const [selectedAssignmentId, setSelectedAssignmentId] = useState(initialAssignmentId);
  const [currentPackage, setCurrentPackage] = useState<ExamPackageSummary | null>(null);
  const [authCodes, setAuthCodes] = useState<CentreAuthCode[]>([]);
  const [release, setRelease] = useState<AssignmentRelease | null>(null);

  // One-time provisioned code banner (never persisted; wiped on dismiss or selection change)
  const [provisionedRawCode, setProvisionedRawCode] = useState<string | null>(null);
  const [provisionNotice, setProvisionNotice] = useState<string | null>(null);

  // Ephemeral form inputs — always cleared immediately after submit
  const [authCodeInput, setAuthCodeInput] = useState("");
  const [shareInput, setShareInput] = useState("");
  const [revokeReasonInput, setRevokeReasonInput] = useState("");
  const [rearmReasonInput, setRearmReasonInput] = useState("");
  const [codeRevokeReason, setCodeRevokeReason] = useState("");

  const [loadingList, setLoadingList] = useState(true);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const selectedAssignment = useMemo(
    () => assignments.find((a) => a.public_id === selectedAssignmentId) ?? null,
    [assignments, selectedAssignmentId]
  );

  useEffect(() => {
    void (async () => {
      setLoadingList(true);
      try {
        const res = await fetchAssignments({ page: 1, pageSize: 100 });
        const eligible = res.items.filter(
          (a) => a.status === "SCHEDULED" || a.status === "ACTIVE" || a.status === "DRAFT"
        );
        setAssignments(eligible);
        if (!initialAssignmentId && eligible.length > 0) {
          setSelectedAssignmentId(eligible[0].public_id);
        }
      } catch (err) {
        setError(err instanceof ApiError ? err.message : "Failed to load exam assignments");
      } finally {
        setLoadingList(false);
      }
    })();
  }, [initialAssignmentId]);

  const loadAssignmentReleaseContext = useCallback(async (assignmentId: string) => {
    if (!assignmentId) {
      setCurrentPackage(null);
      setAuthCodes([]);
      setRelease(null);
      return;
    }
    setLoadingDetail(true);
    setError(null);
    try {
      const [pkgRes, codeList] = await Promise.all([
        fetchPackages({ assignmentPublicId: assignmentId, currentOnly: true, page: 1, pageSize: 5 }),
        fetchCentreAuthCodes(assignmentId),
      ]);
      setCurrentPackage(pkgRes.items[0] ?? null);
      setAuthCodes(codeList);
      try {
        const rel = await fetchReleaseForAssignment(assignmentId);
        setRelease(rel);
      } catch (relErr) {
        if (relErr instanceof ApiError && relErr.status === 404) {
          setRelease(null);
        } else {
          throw relErr;
        }
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load release status");
    } finally {
      setLoadingDetail(false);
    }
  }, []);

  useEffect(() => {
    setProvisionedRawCode(null);
    setProvisionNotice(null);
    setAuthCodeInput("");
    setShareInput("");
    if (selectedAssignmentId) {
      void loadAssignmentReleaseContext(selectedAssignmentId);
    }
  }, [loadAssignmentReleaseContext, selectedAssignmentId]);

  const handleSelectAssignment = (assignmentId: string) => {
    setSelectedAssignmentId(assignmentId);
    setSearchParams(assignmentId ? { assignment: assignmentId } : {});
  };

  const handleProvisionCode = async () => {
    if (!selectedAssignment) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await provisionCentreAuthCode({
        assignment_public_id: selectedAssignment.public_id,
        centre_public_id: selectedAssignment.centre.public_id,
      });
      setProvisionedRawCode(res.raw_authorization_code);
      setProvisionNotice(res.one_time_notice);
      await loadAssignmentReleaseContext(selectedAssignment.public_id);
    } catch (err) {
      setError(
        err instanceof ApiError ? err.message : "Failed to provision centre authorization code"
      );
    } finally {
      setBusy(false);
    }
  };

  const handleRevokeAuthCode = async (codePublicId: string) => {
    if (!selectedAssignment) return;
    if (codeRevokeReason.trim().length < 3) {
      setError("Revoking an authorization code requires a reason (at least 3 characters).");
      return;
    }
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await revokeCentreAuthCode(
        codePublicId,
        codeRevokeReason.trim(),
        selectedAssignment.centre.public_id
      );
      setCodeRevokeReason("");
      setNotice("Authorization code revoked.");
      await loadAssignmentReleaseContext(selectedAssignment.public_id);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to revoke authorization code");
    } finally {
      setBusy(false);
    }
  };

  const handleValidateCode = async (e: FormEvent) => {
    e.preventDefault();
    if (!selectedAssignment) return;
    const submittedCode = authCodeInput.trim();
    // Immediately clear ephemeral input state so secret never lingers in memory/DOM
    setAuthCodeInput("");
    if (!submittedCode) {
      setError("Enter a centre authorization code.");
      return;
    }
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const rel = await validateCentreAuthCode({
        assignment_public_id: selectedAssignment.public_id,
        centre_public_id: selectedAssignment.centre.public_id,
        authorization_code: submittedCode,
      });
      setRelease(rel);
      setProvisionedRawCode(null);
      setProvisionNotice(null);
      setNotice("Centre authorization code verified. Ready for 3-of-5 custodian approvals.");
      await loadAssignmentReleaseContext(selectedAssignment.public_id);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Authorization code validation failed");
    } finally {
      setBusy(false);
    }
  };

  const handleSubmitCustodianShare = async (e: FormEvent) => {
    e.preventDefault();
    if (!release || !selectedAssignment) return;
    const token = shareInput.trim();
    // Immediately wipe React share input state
    setShareInput("");
    if (!token) {
      setError("Enter your Shamir custodian share.");
      return;
    }
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await submitReleaseCustodianShare(release.public_id, {
        share: token,
        assignment_public_id: selectedAssignment.public_id,
        centre_public_id: selectedAssignment.centre.public_id,
      });
      setRelease(updated);
      setNotice(
        updated.status === "AUTHORIZED"
          ? `Threshold met (${updated.approvals_collected}/${updated.required_threshold}). Ready for secure unlock.`
          : `Custodian share accepted in memory (${updated.approvals_collected}/${updated.required_threshold}).`
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to submit custodian share");
    } finally {
      setBusy(false);
    }
  };

  const handleTriggerUnlock = async () => {
    if (!release || !selectedAssignment) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await triggerReleaseUnlock(release.public_id, {
        assignment_public_id: selectedAssignment.public_id,
        centre_public_id: selectedAssignment.centre.public_id,
      });
      setRelease(updated);
      setNotice(
        "Package verified, master key reconstructed & checked, and paper decrypted strictly in server memory."
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Release verification or decryption failed");
      await loadAssignmentReleaseContext(selectedAssignment.public_id);
    } finally {
      setBusy(false);
    }
  };

  const handleRevokeRelease = async (e: FormEvent) => {
    e.preventDefault();
    if (!release || !selectedAssignment) return;
    if (revokeReasonInput.trim().length < 3) {
      setError("Revoking a release requires a reason (at least 3 characters).");
      return;
    }
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await revokeAssignmentRelease(
        release.public_id,
        revokeReasonInput.trim(),
        selectedAssignment.centre.public_id
      );
      setRelease(updated);
      setRevokeReasonInput("");
      setNotice("Release revoked and all in-memory shares/plaintext wiped.");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to revoke release");
    } finally {
      setBusy(false);
    }
  };

  const handleRearmRelease = async (e: FormEvent) => {
    e.preventDefault();
    if (!release || !selectedAssignment) return;
    if (rearmReasonInput.trim().length < 3) {
      setError("Re-arming a release requires a reason (at least 3 characters).");
      return;
    }
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await rearmAssignmentRelease(
        release.public_id,
        rearmReasonInput.trim(),
        selectedAssignment.centre.public_id
      );
      setRelease(updated);
      setRearmReasonInput("");
      setNotice(
        "Release reset for fresh authorization. A new centre code and 3 fresh custodian approvals are required."
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to re-arm release");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <h2 className="page-title">Centre Secure Release &amp; Unlock (Phase 3C)</h2>
          <p className="page-subtitle">
            Authorize a centre assignment via Base32 authorization code, collect 3-of-5 Shamir
            custodian shares strictly in memory, verify SEP3B integrity, and unlock into an
            in-memory paper handle.
          </p>
        </div>
        <div className="actions-row">
          <Link to="/admin/packages" className="btn">
            Encrypted Packages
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

      <div className="panel">
        <div className="panel-header">
          <h3 className="panel-title">Select Centre Exam Assignment</h3>
        </div>
        {loadingList ? (
          <p>Loading exam assignments...</p>
        ) : assignments.length === 0 ? (
          <p>
            No scheduled or active assignments exist.{" "}
            <Link to="/admin/assignments/new">Create an assignment first.</Link>
          </p>
        ) : (
          <div className="filter-bar">
            <div className="field" style={{ flex: 1 }}>
              <label htmlFor="release_assignment_select">Assignment</label>
              <select
                id="release_assignment_select"
                className="select"
                value={selectedAssignmentId}
                onChange={(e) => handleSelectAssignment(e.target.value)}
              >
                {assignments.map((a) => (
                  <option key={a.public_id} value={a.public_id}>
                    {a.exam_session.title} — {a.centre.centre_code} ({a.centre.name}) — Paper #
                    {a.paper_index ?? "?"} [{a.status}]
                  </option>
                ))}
              </select>
            </div>
            {selectedAssignment && (
              <Link
                to={`/admin/assignments/${encodeURIComponent(selectedAssignment.public_id)}`}
                className="btn"
              >
                Assignment Detail
              </Link>
            )}
          </div>
        )}
      </div>

      {loadingDetail && (
        <div className="panel">
          <p>Loading release status and verification state...</p>
        </div>
      )}

      {selectedAssignment && !loadingDetail && (
        <>
          <div className="stats-grid">
            <div className="stat-card">
              <div className="stat-label">Exam Centre</div>
              <div className="stat-value mono">{selectedAssignment.centre.centre_code}</div>
              <div className="page-subtitle">{selectedAssignment.centre.name}</div>
            </div>
            <div className="stat-card">
              <div className="stat-label">Session Window</div>
              <div className="stat-value">
                <AssignmentStatusBadge status={selectedAssignment.status} />
              </div>
              <div className="page-subtitle mono">
                {selectedAssignment.exam_session.start_utc}
              </div>
            </div>
            <div className="stat-card">
              <div className="stat-label">Current Package</div>
              <div className="stat-value">
                {currentPackage ? (
                  <PackageStatusBadge status={currentPackage.status} />
                ) : (
                  <span className="badge badge-neutral">NONE</span>
                )}
              </div>
              {currentPackage?.latest_readiness_status && (
                <div style={{ marginTop: "6px" }}>
                  <ReadinessStatusBadge
                    status={currentPackage.latest_readiness_status}
                    valid={Boolean(currentPackage.latest_readiness_valid)}
                  />
                </div>
              )}
            </div>
            <div className="stat-card">
              <div className="stat-label">Release State</div>
              <div className="stat-value">
                {release ? (
                  <ReleaseStatusBadge status={release.status} />
                ) : (
                  <span className="badge badge-neutral">NOT_INITIATED</span>
                )}
              </div>
              {release && (
                <div className="page-subtitle">
                  Approvals: {release.approvals_collected}/{release.required_threshold} | In-memory
                  shares: {release.in_memory_shares_present}
                </div>
              )}
            </div>
          </div>

          <div className="panel">
            <div className="panel-header">
              <h3 className="panel-title">1. Provision / Manage Centre Authorization Code</h3>
              <button
                type="button"
                className="btn btn-primary"
                disabled={
                  busy ||
                  !currentPackage ||
                  release?.status === "DECRYPTED" ||
                  selectedAssignment.status === "DRAFT"
                }
                onClick={() => void handleProvisionCode()}
              >
                Generate Authorization Code
              </button>
            </div>
            {provisionedRawCode && (
              <div className="alert alert-success" role="status">
                <div>
                  <strong>One-Time Centre Authorization Code:</strong>{" "}
                  <code className="mono">{provisionedRawCode}</code>
                </div>
                {provisionNotice && <div>{provisionNotice}</div>}
                <button
                  type="button"
                  className="btn btn-sm"
                  style={{ marginTop: "8px" }}
                  onClick={() => {
                    setProvisionedRawCode(null);
                    setProvisionNotice(null);
                  }}
                >
                  Dismiss Code From Screen
                </button>
              </div>
            )}

            {authCodes.length === 0 ? (
              <p>No authorization codes have been provisioned for this assignment yet.</p>
            ) : (
              <>
                <div className="filter-bar" style={{ marginBottom: "8px" }}>
                  <div className="field" style={{ flex: 1 }}>
                    <label htmlFor="code_revoke_reason">Revoke Reason (if revoking active code)</label>
                    <input
                      id="code_revoke_reason"
                      className="input"
                      autoComplete="off"
                      value={codeRevokeReason}
                      onChange={(e) => setCodeRevokeReason(e.target.value)}
                      placeholder="Required reason before clicking Revoke Code"
                    />
                  </div>
                </div>
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Version</th>
                        <th>Pkg Ver</th>
                        <th>Status</th>
                        <th>Expires (UTC)</th>
                        <th>Issued By</th>
                        <th>Action</th>
                      </tr>
                    </thead>
                    <tbody>
                      {authCodes.map((c) => (
                        <tr key={c.public_id}>
                          <td className="mono">{c.format_version}</td>
                          <td className="mono">v{c.package_version}</td>
                          <td>{c.status}</td>
                          <td className="mono">{c.expires_at}</td>
                          <td>{c.created_by_username}</td>
                          <td>
                            {c.status === "ACTIVE" ? (
                              <button
                                type="button"
                                className="btn btn-sm btn-danger"
                                disabled={busy}
                                onClick={() => void handleRevokeAuthCode(c.public_id)}
                              >
                                Revoke Code
                              </button>
                            ) : (
                              <span>{c.used_at ? `Used ${c.used_at}` : c.revoke_reason ?? "—"}</span>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </div>

          <div className="panel security-zone">
            <div className="panel-header">
              <h3 className="panel-title">2. Validate Centre Authorization Code</h3>
            </div>
            <form onSubmit={(e) => void handleValidateCode(e)} autoComplete="off">
              <div className="filter-bar">
                <div className="field" style={{ flex: 1 }}>
                  <label htmlFor="centre_auth_code_entry">
                    Centre Authorization Code (Base32)
                  </label>
                  <input
                    id="centre_auth_code_entry"
                    type="password"
                    className="input mono"
                    autoComplete="off"
                    value={authCodeInput}
                    onChange={(e) => setAuthCodeInput(e.target.value)}
                    placeholder="V1-XXXXX-XXXXX-... (cleared immediately on submit)"
                  />
                </div>
                <button
                  type="submit"
                  className="btn btn-primary"
                  disabled={busy || !authCodeInput.trim()}
                >
                  Validate &amp; Begin Release
                </button>
              </div>
            </form>
          </div>

          {release && (
            <div className="panel security-zone">
              <div className="panel-header">
                <h3 className="panel-title">
                  3. In-Memory Shamir 3-of-5 Custodian Approvals &amp; Decryption
                </h3>
                <ReleaseStatusBadge status={release.status} />
              </div>

              <p>
                Custodian threshold:{" "}
                <strong>
                  {release.approvals_collected} / {release.required_threshold}
                </strong>{" "}
                | In-memory shares buffered: <strong>{release.in_memory_shares_present}</strong> |
                Deployment mode: <span className="mono">{release.deployment_mode}</span> |
                Revocation check:{" "}
                <span className="mono">{release.revocation_check_status ?? "PENDING"}</span>
              </p>

              {release.approvals.length > 0 && (
                <div className="table-wrap" style={{ marginBottom: "16px" }}>
                  <table>
                    <thead>
                      <tr>
                        <th>Custodian Slot</th>
                        <th>Administrator</th>
                        <th>Approved At (UTC)</th>
                      </tr>
                    </thead>
                    <tbody>
                      {release.approvals.map((app) => (
                        <tr key={app.share_index}>
                          <td className="mono">Slot #{app.share_index}</td>
                          <td>{app.custodian_username}</td>
                          <td className="mono">{app.approved_at}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              {release.status === "PENDING" && release.code_verified_at && (
                <form
                  onSubmit={(e) => void handleSubmitCustodianShare(e)}
                  autoComplete="off"
                  style={{ marginBottom: "16px" }}
                >
                  <div className="filter-bar">
                    <div className="field" style={{ flex: 1 }}>
                      <label htmlFor="custodian_share_entry">
                        Authenticated Custodian Shamir Share (Held in Memory Only)
                      </label>
                      <input
                        id="custodian_share_entry"
                        type="password"
                        className="input mono"
                        autoComplete="off"
                        value={shareInput}
                        onChange={(e) => setShareInput(e.target.value)}
                        placeholder="SSS1:<index>:<hex> (cleared on submit)"
                      />
                    </div>
                    <button
                      type="submit"
                      className="btn btn-primary"
                      disabled={busy || !shareInput.trim() || !release.current_user_is_custodian}
                    >
                      Submit Custodian Share
                    </button>
                  </div>
                  {!release.current_user_is_custodian && (
                    <div className="alert alert-error">
                      Signed-in administrator is not registered as an active key custodian.
                    </div>
                  )}
                </form>
              )}

              {release.status === "AUTHORIZED" && (
                <div className="actions-row" style={{ marginBottom: "16px" }}>
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={busy}
                    onClick={() => void handleTriggerUnlock()}
                  >
                    Verify Package &amp; Unlock in Memory
                  </button>
                </div>
              )}

              {release.status === "DECRYPTED" && (
                <div className="alert alert-success" role="status">
                  Paper decrypted strictly in server memory (handle active:{" "}
                  <strong>{release.in_memory_plaintext_active ? "YES" : "NO"}</strong>, expires{" "}
                  <span className="mono">{release.expires_at ?? "N/A"}</span>). Plaintext, DEKs, and
                  keys are never returned to browsers or written to disk.
                </div>
              )}

              {release.failure_reason && (
                <div className="alert alert-error" role="alert">
                  Failure / Interruption detail: {release.failure_reason}
                </div>
              )}

              {release.verification_checks.length > 0 && (
                <div className="table-wrap" style={{ marginBottom: "16px" }}>
                  <table>
                    <thead>
                      <tr>
                        <th>Verification Check</th>
                        <th>Outcome</th>
                        <th>Detail</th>
                      </tr>
                    </thead>
                    <tbody>
                      {release.verification_checks.map((chk) => (
                        <tr key={chk.name}>
                          <td className="mono">{chk.name}</td>
                          <td>
                            <span
                              className={
                                chk.status === "PASS"
                                  ? "badge badge-approved"
                                  : chk.status === "NOT CHECKED"
                                    ? "badge badge-neutral"
                                    : "badge badge-rejected"
                              }
                            >
                              {chk.status}
                            </span>
                          </td>
                          <td>{chk.detail}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              <div className="form-grid">
                {release.status !== "REVOKED" && (
                  <form onSubmit={(e) => void handleRevokeRelease(e)} autoComplete="off">
                    <div className="filter-bar">
                      <div className="field" style={{ flex: 1 }}>
                        <label htmlFor="release_revoke_reason">Revoke &amp; Wipe Memory Reason</label>
                        <input
                          id="release_revoke_reason"
                          className="input"
                          value={revokeReasonInput}
                          onChange={(e) => setRevokeReasonInput(e.target.value)}
                          placeholder="Reason to abort release & wipe memory"
                        />
                      </div>
                      <button type="submit" className="btn btn-danger" disabled={busy}>
                        Revoke &amp; Wipe Release
                      </button>
                    </div>
                  </form>
                )}

                {(release.status === "FAILED" ||
                  release.status === "INTERRUPTED" ||
                  release.status === "REVOKED" ||
                  release.status === "EXPIRED") && (
                  <form onSubmit={(e) => void handleRearmRelease(e)} autoComplete="off">
                    <div className="filter-bar">
                      <div className="field" style={{ flex: 1 }}>
                        <label htmlFor="release_rearm_reason">
                          Re-Arm Reason (Fresh Code &amp; 3 Approvals Required)
                        </label>
                        <input
                          id="release_rearm_reason"
                          className="input"
                          value={rearmReasonInput}
                          onChange={(e) => setRearmReasonInput(e.target.value)}
                          placeholder="Explicit admin justification for re-release"
                        />
                      </div>
                      <button type="submit" className="btn" disabled={busy}>
                        Re-Arm for Re-Release
                      </button>
                    </div>
                  </form>
                )}
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}
