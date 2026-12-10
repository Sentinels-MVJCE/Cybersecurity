import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import {
  ApiError,
  exportSyncBundle,
  extendCandidateDeadline,
  fetchAnswerKeyStatus,
  fetchAssignments,
  fetchBackups,
  fetchCandidateMonitoring,
  fetchCandidateVariantMapping,
  fetchImportedAuditLogs,
  fetchSyncBundles,
  fetchSyncConflicts,
  importSyncBundle,
  provisionAnswerKey,
  provisionCandidateRoster,
  submitAnswerKeyShare,
  triggerEncryptedBackup,
  unlockAndScoreAnswerKey,
} from "../api/client";
import type {
  AnswerKeyStatus,
  AssignmentSummary,
  CandidateMonitorItem,
  CandidateVariantAudit,
  EncryptedAnswerBackup,
  ImportedAuditItem,
  SyncBundleInfo,
  SyncConflictItem,
} from "../api/types";

export function AdminCbtMonitorPage() {
  const [assignments, setAssignments] = useState<AssignmentSummary[]>([]);
  const [selectedAssignmentId, setSelectedAssignmentId] = useState("");
  const [candidates, setCandidates] = useState<CandidateMonitorItem[]>([]);
  const [backups, setBackups] = useState<EncryptedAnswerBackup[]>([]);
  const [answerKey, setAnswerKey] = useState<AnswerKeyStatus | null>(null);
  const [syncBundles, setSyncBundles] = useState<SyncBundleInfo[]>([]);
  const [syncConflicts, setSyncConflicts] = useState<SyncConflictItem[]>([]);
  const [importedAudits, setImportedAudits] = useState<ImportedAuditItem[]>([]);
  const [variantAudit, setVariantAudit] = useState<CandidateVariantAudit | null>(null);

  // Roster provision inputs (passcode cleared immediately)
  const [rollInput, setRollInput] = useState("");
  const [nameInput, setNameInput] = useState("");
  const [passcodeInput, setPasscodeInput] = useState("");
  const [akShareInput, setAkShareInput] = useState("");
  const [extMinutes, setExtMinutes] = useState("15");
  const [extReason, setExtReason] = useState("");
  const [importPath, setImportPath] = useState("");

  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const selectedAssignment = useMemo(
    () => assignments.find((a) => a.public_id === selectedAssignmentId) ?? null,
    [assignments, selectedAssignmentId]
  );

  useEffect(() => {
    void (async () => {
      try {
        const res = await fetchAssignments({ page: 1, pageSize: 100 });
        setAssignments(res.items);
        if (res.items.length > 0) setSelectedAssignmentId(res.items[0].public_id);
      } catch (err) {
        setError(err instanceof ApiError ? err.message : "Failed to load assignments");
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  const loadAll = useCallback(async (assignmentId: string) => {
    if (!assignmentId) return;
    setError(null);
    try {
      const [cands, bks, syncs, conflicts, impAudits] = await Promise.all([
        fetchCandidateMonitoring(assignmentId),
        fetchBackups(assignmentId),
        fetchSyncBundles(assignmentId),
        fetchSyncConflicts(assignmentId).catch(() => []),
        fetchImportedAuditLogs(assignmentId).catch(() => []),
      ]);
      setCandidates(cands);
      setBackups(bks);
      setSyncBundles(syncs);
      setSyncConflicts(conflicts);
      setImportedAudits(impAudits);
      try {
        setAnswerKey(await fetchAnswerKeyStatus(assignmentId));
      } catch (akErr) {
        if (akErr instanceof ApiError && akErr.status === 404) setAnswerKey(null);
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load CBT monitor");
    }
  }, []);

  useEffect(() => {
    if (selectedAssignmentId) void loadAll(selectedAssignmentId);
  }, [loadAll, selectedAssignmentId]);

  const handleProvisionCandidate = async (e: FormEvent) => {
    e.preventDefault();
    if (!selectedAssignment) return;
    const pin = passcodeInput;
    setPasscodeInput("");
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await provisionCandidateRoster({
        assignment_public_id: selectedAssignment.public_id,
        centre_public_id: selectedAssignment.centre.public_id,
        candidates: [
          {
            roll_number: rollInput.trim(),
            full_name: nameInput.trim(),
            passcode: pin,
          },
        ],
      });
      setRollInput("");
      setNameInput("");
      setNotice("Candidate provisioned to offline roster.");
      await loadAll(selectedAssignment.public_id);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Roster provisioning failed");
    } finally {
      setBusy(false);
    }
  };

  const handleInspectVariant = async (candPublicId: string) => {
    setBusy(true);
    setError(null);
    try {
      setVariantAudit(await fetchCandidateVariantMapping(candPublicId));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load variant mapping");
    } finally {
      setBusy(false);
    }
  };

  const handleExtendTime = async (candPublicId: string) => {
    if (!extReason.trim() || extReason.trim().length < 3) {
      setError("Time extension requires an audited reason.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await extendCandidateDeadline(candPublicId, Number(extMinutes), extReason.trim());
      setExtReason("");
      setNotice("Candidate deadline extended cleanly.");
      await loadAll(selectedAssignmentId);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to extend deadline");
    } finally {
      setBusy(false);
    }
  };

  const handleTriggerBackup = async () => {
    setBusy(true);
    setError(null);
    try {
      await triggerEncryptedBackup(selectedAssignmentId);
      setNotice("Encrypted local answer backup created.");
      await loadAll(selectedAssignmentId);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Backup failed");
    } finally {
      setBusy(false);
    }
  };

  const handleProvisionAk = async () => {
    setBusy(true);
    setError(null);
    try {
      setAnswerKey(await provisionAnswerKey(selectedAssignmentId));
      setNotice("Separate answer key sealed with AES-256-GCM + Ed25519.");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to seal answer key");
    } finally {
      setBusy(false);
    }
  };

  const handleSubmitAkShare = async (e: FormEvent) => {
    e.preventDefault();
    const share = akShareInput.trim();
    setAkShareInput("");
    setBusy(true);
    setError(null);
    try {
      setAnswerKey(await submitAnswerKeyShare(selectedAssignmentId, share));
      setNotice("Post-exam answer-key custodian approval recorded in memory.");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Answer key approval rejected");
    } finally {
      setBusy(false);
    }
  };

  const handleUnlockAk = async () => {
    setBusy(true);
    setError(null);
    try {
      setAnswerKey(await unlockAndScoreAnswerKey(selectedAssignmentId));
      setNotice("Post-exam answer key unlocked & scored in memory.");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Answer key unlock failed");
    } finally {
      setBusy(false);
    }
  };

  const handleExportSync = async () => {
    setBusy(true);
    setError(null);
    try {
      const b = await exportSyncBundle(selectedAssignmentId);
      if (b.storage_path) setImportPath(b.storage_path);
      setNotice("Signed & encrypted post-exam sync bundle exported.");
      await loadAll(selectedAssignmentId);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Sync export failed");
    } finally {
      setBusy(false);
    }
  };

  const handleImportSync = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const b = await importSyncBundle(selectedAssignmentId, importPath.trim());
      setNotice(
        b.replayed_existing
          ? "Idempotent sync replay: bundle already imported with matching digest."
          : "Sync bundle verified & imported cleanly."
      );
      await loadAll(selectedAssignmentId);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Sync import rejected");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <h2 className="page-title">Offline CBT Monitor, Answer Key &amp; Sync (Phase 3D)</h2>
          <p className="page-subtitle">
            Provision local rosters, monitor progress without answer leakage, trigger encrypted
            backups, authorize post-exam scoring, and synchronize signed bundles.
          </p>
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
        {loading ? (
          <p>Loading assignments...</p>
        ) : (
          <div className="field">
            <label htmlFor="cbt_monitor_assignment">Assignment</label>
            <select
              id="cbt_monitor_assignment"
              className="select"
              value={selectedAssignmentId}
              onChange={(e) => setSelectedAssignmentId(e.target.value)}
            >
              {assignments.map((a) => (
                <option key={a.public_id} value={a.public_id}>
                  {a.exam_session.title} — {a.centre.centre_code} ({a.status})
                </option>
              ))}
            </select>
          </div>
        )}
      </div>

      {selectedAssignment && (
        <>
          <div className="panel">
            <div className="panel-header">
              <h3 className="panel-title">Roster &amp; Live Candidate Progress</h3>
              <button
                type="button"
                className="btn"
                disabled={busy}
                onClick={() => void handleTriggerBackup()}
              >
                Trigger Encrypted Backup
              </button>
            </div>

            <form
              onSubmit={(e) => void handleProvisionCandidate(e)}
              autoComplete="off"
              style={{ marginBottom: "16px" }}
            >
              <div className="filter-bar">
                <div className="field">
                  <label htmlFor="roster_roll">Roll Number</label>
                  <input
                    id="roster_roll"
                    className="input mono"
                    value={rollInput}
                    onChange={(e) => setRollInput(e.target.value)}
                    placeholder="CAND-001"
                    required
                  />
                </div>
                <div className="field" style={{ flex: 1 }}>
                  <label htmlFor="roster_name">Full Name</label>
                  <input
                    id="roster_name"
                    className="input"
                    value={nameInput}
                    onChange={(e) => setNameInput(e.target.value)}
                    placeholder="Candidate Name"
                    required
                  />
                </div>
                <div className="field">
                  <label htmlFor="roster_passcode">Exam Passcode</label>
                  <input
                    id="roster_passcode"
                    type="password"
                    className="input mono"
                    autoComplete="off"
                    value={passcodeInput}
                    onChange={(e) => setPasscodeInput(e.target.value)}
                    required
                  />
                </div>
                <button type="submit" className="btn btn-primary" disabled={busy}>
                  Add Candidate
                </button>
              </div>
            </form>

            <div className="filter-bar" style={{ marginBottom: "8px" }}>
              <div className="field">
                <label htmlFor="ext_minutes">Extension (min)</label>
                <input
                  id="ext_minutes"
                  type="number"
                  className="input"
                  value={extMinutes}
                  onChange={(e) => setExtMinutes(e.target.value)}
                />
              </div>
              <div className="field" style={{ flex: 1 }}>
                <label htmlFor="ext_reason">Audited Extension Reason</label>
                <input
                  id="ext_reason"
                  className="input"
                  value={extReason}
                  onChange={(e) => setExtReason(e.target.value)}
                  placeholder="Required if extending candidate time"
                />
              </div>
            </div>

            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Roll</th>
                    <th>Name</th>
                    <th>Status</th>
                    <th>Saved / Answered</th>
                    <th>Anomalies</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {candidates.map((c) => (
                    <tr key={c.public_id}>
                      <td className="mono">{c.roll_number}</td>
                      <td>{c.full_name}</td>
                      <td>{c.status}</td>
                      <td className="mono">
                        {c.save_count} saves / {c.answered_count} Qs
                      </td>
                      <td className="mono">{c.anomaly_count}</td>
                      <td className="actions-row">
                        {c.has_variant && (
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() => void handleInspectVariant(c.public_id)}
                          >
                            Variant Map
                          </button>
                        )}
                        {c.status !== "SUBMITTED" && (
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() => void handleExtendTime(c.public_id)}
                          >
                            +Extend
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {variantAudit && (
            <div className="panel security-zone">
              <div className="panel-header">
                <h3 className="panel-title">
                  Protected Variant Mapping — {variantAudit.roll_number}
                </h3>
              </div>
              <div className="alert alert-error">{variantAudit.investigative_notice}</div>
              <p className="mono">Fingerprint: {variantAudit.variant_fingerprint_sha256}</p>
            </div>
          )}

          <div className="panel security-zone">
            <div className="panel-header">
              <h3 className="panel-title">Separate Post-Exam Answer Key Release &amp; Scoring</h3>
              <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void handleProvisionAk()}>
                Provision Sealed Key
              </button>
            </div>
            {answerKey && (
              <>
                <p>
                  Status: <strong>{answerKey.status}</strong> | Approvals:{" "}
                  <strong>
                    {answerKey.approvals_collected}/{answerKey.required_threshold}
                  </strong>
                </p>
                {answerKey.status !== "DECRYPTED" && (
                  <form onSubmit={(e) => void handleSubmitAkShare(e)} autoComplete="off" style={{ marginBottom: "12px" }}>
                    <div className="filter-bar">
                      <div className="field" style={{ flex: 1 }}>
                        <label htmlFor="ak_share">Post-Exam Custodian Shamir Share</label>
                        <input
                          id="ak_share"
                          type="password"
                          className="input mono"
                          autoComplete="off"
                          value={akShareInput}
                          onChange={(e) => setAkShareInput(e.target.value)}
                          placeholder="SSS1:..."
                        />
                      </div>
                      <button type="submit" className="btn btn-primary" disabled={busy || !akShareInput.trim()}>
                        Approve Key Unlock
                      </button>
                      {answerKey.status === "AUTHORIZED" && (
                        <button type="button" className="btn btn-danger" disabled={busy} onClick={() => void handleUnlockAk()}>
                          Decrypt Key &amp; Score
                        </button>
                      )}
                    </div>
                  </form>
                )}
                {answerKey.scores && (
                  <div className="table-wrap">
                    <table>
                      <thead>
                        <tr>
                          <th>Roll</th>
                          <th>Submitted</th>
                          <th>Correct</th>
                        </tr>
                      </thead>
                      <tbody>
                        {answerKey.scores.map((s) => (
                          <tr key={s.candidate_public_id}>
                            <td className="mono">{s.roll_number}</td>
                            <td>{s.submitted ? "YES" : "NO"}</td>
                            <td className="mono">
                              {s.correct_count} / {s.total_questions}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </>
            )}
          </div>

          <div className="panel">
            <div className="panel-header">
              <h3 className="panel-title">
                Encrypted Backups ({backups.length}) &amp; Signed Sync ({syncBundles.length})
              </h3>
              <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void handleExportSync()}>
                Export Signed Sync Bundle
              </button>
            </div>
            <form onSubmit={(e) => void handleImportSync(e)} style={{ marginBottom: "12px" }}>
              <div className="filter-bar">
                <div className="field" style={{ flex: 1 }}>
                  <label htmlFor="sync_import_path">Sync Bundle Relative Path</label>
                  <input
                    id="sync_import_path"
                    className="input mono"
                    value={importPath}
                    onChange={(e) => setImportPath(e.target.value)}
                    placeholder="CTR-.../.../sync_....sync.json"
                    required
                  />
                </div>
                <button type="submit" className="btn" disabled={busy || !importPath.trim()}>
                  Import &amp; Verify Bundle
                </button>
              </div>
            </form>

            {syncBundles.length > 0 && (
              <div className="table-wrap" style={{ marginBottom: "16px" }}>
                <table>
                  <thead>
                    <tr>
                      <th>Direction</th>
                      <th>Bundle</th>
                      <th>Status</th>
                      <th>Conflicts</th>
                      <th>Imported Audits</th>
                      <th>Created</th>
                    </tr>
                  </thead>
                  <tbody>
                    {syncBundles.map((b) => (
                      <tr key={b.public_id}>
                        <td>{b.direction}</td>
                        <td className="mono">{b.bundle_uuid.slice(0, 8)}...</td>
                        <td>{b.status}</td>
                        <td className="mono">{b.conflicts_count ?? 0}</td>
                        <td className="mono">{b.imported_audit_count ?? 0}</td>
                        <td className="mono">{b.created_at}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            <h4 className="panel-title" style={{ marginBottom: "8px" }}>
              Sync Conflicts Review ({syncConflicts.length})
            </h4>
            {syncConflicts.length === 0 ? (
              <p className="muted" style={{ marginBottom: "14px" }}>
                No synchronization conflicts flagged for this assignment.
              </p>
            ) : (
              <div className="table-wrap" style={{ marginBottom: "16px" }}>
                <table>
                  <thead>
                    <tr>
                      <th>Type</th>
                      <th>Question</th>
                      <th>Status</th>
                      <th>Bundle</th>
                    </tr>
                  </thead>
                  <tbody>
                    {syncConflicts.map((c) => (
                      <tr key={c.public_id}>
                        <td>{c.conflict_type}</td>
                        <td className="mono">{c.question_ref ?? "Submission/Variant"}</td>
                        <td>{c.resolution_status}</td>
                        <td className="mono">{c.bundle_uuid.slice(0, 8)}...</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            <h4 className="panel-title" style={{ marginBottom: "8px" }}>
              Verified Imported Offline Audit Chain ({importedAudits.length} events)
            </h4>
            {importedAudits.length === 0 ? (
              <p className="muted">No offline audit chains imported yet.</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Seq</th>
                      <th>Event</th>
                      <th>Actor</th>
                      <th>Hash Prefix</th>
                      <th>Source Time</th>
                    </tr>
                  </thead>
                  <tbody>
                    {importedAudits.slice(-10).map((evt) => (
                      <tr key={evt.public_id}>
                        <td className="mono">#{evt.source_sequence}</td>
                        <td>{evt.event_type}</td>
                        <td className="mono">{evt.actor_username}</td>
                        <td className="mono">{evt.event_hash.slice(0, 12)}...</td>
                        <td className="mono">{evt.source_created_at}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
