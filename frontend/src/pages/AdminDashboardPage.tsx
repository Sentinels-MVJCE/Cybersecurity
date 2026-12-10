import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  ApiError,
  fetchAdminQuestions,
  fetchAuditLogs,
  fetchKeyCustodianRoster,
  fetchKeyReleaseSessions,
  fetchLeakReports,
  fetchPaperBatches,
  fetchPapers,
  unlockLeakFalseAlarm,
  unlockLeakWithReplacement,
} from "../api/client";
import type {
  AuditLogEntry,
  KeyCustodianRoster,
  KeyReleaseSession,
  LeakReportInfo,
  PaperBatchSummary,
  PaperSummary,
  Question,
} from "../api/types";
import { StatusBadge } from "../components/StatusBadge";

interface DashboardMetrics {
  totalQuestions: number;
  pendingCount: number;
  approvedCount: number;
  rejectedCount: number;
  paperCount: number;
}

export function AdminDashboardPage() {
  const [metrics, setMetrics] = useState<DashboardMetrics | null>(null);
  const [pendingQuestions, setPendingQuestions] = useState<Question[]>([]);
  const [papers, setPapers] = useState<PaperSummary[]>([]);
  const [batches, setBatches] = useState<PaperBatchSummary[]>([]);
  const [roster, setRoster] = useState<KeyCustodianRoster | null>(null);
  const [sessions, setSessions] = useState<KeyReleaseSession[]>([]);
  const [auditEvents, setAuditEvents] = useState<AuditLogEntry[]>([]);
  const [chainValid, setChainValid] = useState<boolean>(true);
  const [leakReports, setLeakReports] = useState<LeakReportInfo[]>([]);
  const [replacementByReport, setReplacementByReport] = useState<Record<string, string>>({});
  const [reasonByReport, setReasonByReport] = useState<Record<string, string>>({});
  const [unlockFeedback, setUnlockFeedback] = useState<string | null>(null);
  const [unlockError, setUnlockError] = useState<string | null>(null);
  const [submittingReportId, setSubmittingReportId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    async function load() {
      setLoading(true);
      setError(null);
      try {
        const [
          allQ,
          pendingQ,
          approvedQ,
          rejectedQ,
          paperList,
          batchList,
          keyRoster,
          keySessions,
          logs,
          activeLocks,
        ] = await Promise.all([
          fetchAdminQuestions({ page: 1, pageSize: 1 }),
          fetchAdminQuestions({ status: "PENDING", page: 1, pageSize: 5 }),
          fetchAdminQuestions({ status: "APPROVED", page: 1, pageSize: 1 }),
          fetchAdminQuestions({ status: "REJECTED", page: 1, pageSize: 1 }),
          fetchPapers(),
          fetchPaperBatches(),
          fetchKeyCustodianRoster(),
          fetchKeyReleaseSessions(),
          fetchAuditLogs(1, 5),
          fetchLeakReports("ACTIVE_LOCK").catch(() => []),
        ]);
        if (!active) return;
        setMetrics({
          totalQuestions: allQ.total,
          pendingCount: pendingQ.total,
          approvedCount: approvedQ.total,
          rejectedCount: rejectedQ.total,
          paperCount: paperList.length,
        });
        setPendingQuestions(pendingQ.items);
        setPapers(paperList.slice(0, 5));
        setBatches(batchList.slice(0, 3));
        setRoster(keyRoster);
        setSessions(keySessions.slice(0, 5));
        setAuditEvents(logs.items);
        setChainValid(logs.chain_valid);
        setLeakReports(activeLocks);
      } catch (err) {
        if (active) {
          setError(err instanceof ApiError ? err.message : "Failed to load dashboard");
        }
      } finally {
        if (active) setLoading(false);
      }
    }
    void load();
    return () => {
      active = false;
    };
  }, []);

  async function refreshActiveLocks() {
    const activeLocks = await fetchLeakReports("ACTIVE_LOCK").catch(() => []);
    setLeakReports(activeLocks);
  }

  async function handleReplacementUnlock(report: LeakReportInfo) {
    const replacementId = (replacementByReport[report.public_id] ?? "").trim();
    const reason = (reasonByReport[report.public_id] ?? "").trim();
    if (!replacementId) {
      setUnlockError("Provide the replacement question public ID before approving unlock.");
      return;
    }
    if (reason.length < 5) {
      setUnlockError("Provide a written unlock reason (at least 5 characters).");
      return;
    }
    setSubmittingReportId(report.public_id);
    setUnlockError(null);
    setUnlockFeedback(null);
    try {
      const res = await unlockLeakWithReplacement(report.public_id, replacementId, reason);
      setUnlockFeedback(
        `Unlocked with replacement. Regenerated ${res.regenerated_paper_public_ids.length} paper(s) and repackaged ${res.repackaged_package_public_ids.length} package(s). Fresh Phase 3C release is required.`
      );
      await refreshActiveLocks();
    } catch (err) {
      setUnlockError(err instanceof ApiError ? err.message : "Replacement unlock failed");
    } finally {
      setSubmittingReportId(null);
    }
  }

  async function handleFalseAlarmUnlock(report: LeakReportInfo) {
    const reason = (reasonByReport[report.public_id] ?? "").trim();
    if (reason.length < 5) {
      setUnlockError("Provide a written false-alarm reason (at least 5 characters).");
      return;
    }
    setSubmittingReportId(report.public_id);
    setUnlockError(null);
    setUnlockFeedback(null);
    try {
      const res = await unlockLeakFalseAlarm(report.public_id, reason);
      setUnlockFeedback(
        `Unlocked as false alarm (${res.resolution_reason}). Fresh Phase 3C release is required before resuming delivery.`
      );
      await refreshActiveLocks();
    } catch (err) {
      setUnlockError(err instanceof ApiError ? err.message : "False-alarm unlock failed");
    } finally {
      setSubmittingReportId(null);
    }
  }

  return (
    <div>
      <div className="page-header">
        <div>
          <h2 className="page-title">Admin / Trustee Dashboard</h2>
          <p className="page-subtitle">
            Unified examination bank administration, paper generation, and Shamir 3-of-5 key authorization.
          </p>
        </div>
        <div className="actions-row">
          <Link to="/admin/questions" className="btn">
            Review Question Bank
          </Link>
          <Link to="/admin/manage" className="btn">
            Setters & Topics
          </Link>
          <Link to="/admin/papers" className="btn btn-primary">
            Generate Paper
          </Link>
        </div>
      </div>

      {error && (
        <div className="alert alert-error" role="alert">
          {error}
        </div>
      )}

      {unlockError && (
        <div className="alert alert-error" role="alert">
          {unlockError}
        </div>
      )}

      {unlockFeedback && (
        <div className="alert alert-success" role="status">
          {unlockFeedback}
        </div>
      )}

      {leakReports.length > 0 && (
        <div className="panel security-zone" role="region" aria-label="Active Leak-Response Locks">
          <div className="panel-header">
            <div>
              <h3 className="panel-title">
                Leak-Response Lock Alert ({leakReports.length} active lock
                {leakReports.length === 1 ? "" : "s"})
              </h3>
              <p className="page-subtitle">
                Affected paper(s) are locked, in-memory handles wiped, and unreleased packages revoked. Insert an
                approved replacement question referencing the leaked question or record a false-alarm unlock, then issue
                a fresh Phase 3C release.
              </p>
            </div>
          </div>

          <div style={{ display: "grid", gap: "0.75rem" }}>
            {leakReports.map((report) => {
              const busy = submittingReportId === report.public_id;
              return (
                <div
                  key={report.public_id}
                  className="card"
                  style={{ borderColor: "var(--danger, #dc2626)" }}
                >
                  <div className="actions-row" style={{ justifyContent: "space-between", flexWrap: "wrap" }}>
                    <div>
                      <strong>Report {report.public_id}</strong>{" "}
                      <span className="badge badge-rejected">{report.source}</span>{" "}
                      {report.investigation_flag === "NEEDS_INVESTIGATION" && (
                        <span className="badge badge-pending">NEEDS_INVESTIGATION (not proven leak)</span>
                      )}
                    </div>
                    <span className="page-subtitle">{new Date(report.created_at).toLocaleString()}</span>
                  </div>
                  <p style={{ marginTop: "0.35rem" }}>
                    <strong>Reporter:</strong> {report.reporter_username} · <strong>Question Ref:</strong>{" "}
                    <code>{report.question_public_id}</code> · <strong>Paper Ref:</strong>{" "}
                    <code>{report.paper_public_id ?? "N/A"}</code> · <strong>Reason:</strong> {report.reason}
                  </p>

                  <div className="actions-row" style={{ gap: "0.5rem", flexWrap: "wrap", marginTop: "0.5rem" }}>
                    <input
                      type="text"
                      className="input"
                      aria-label={`Replacement question reference for ${report.public_id}`}
                      placeholder="Replacement question public ID (e.g. q_...)"
                      value={replacementByReport[report.public_id] ?? ""}
                      onChange={(e) =>
                        setReplacementByReport((prev) => ({
                          ...prev,
                          [report.public_id]: e.target.value,
                        }))
                      }
                      style={{ minWidth: "240px" }}
                    />
                    <input
                      type="text"
                      className="input"
                      aria-label={`Unlock reason for ${report.public_id}`}
                      placeholder="Written unlock / false-alarm reason"
                      value={reasonByReport[report.public_id] ?? ""}
                      onChange={(e) =>
                        setReasonByReport((prev) => ({
                          ...prev,
                          [report.public_id]: e.target.value,
                        }))
                      }
                      style={{ minWidth: "240px" }}
                    />
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      disabled={busy}
                      onClick={() => void handleReplacementUnlock(report)}
                    >
                      Approve Unlock with Replacement
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm"
                      disabled={busy}
                      onClick={() => void handleFalseAlarmUnlock(report)}
                    >
                      Unlock (False Alarm)
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      <div className="card-grid">
        <div className="card">
          <div className="card-label">Total Questions</div>
          <div className="card-value">{loading ? "—" : metrics?.totalQuestions ?? 0}</div>
        </div>
        <div className="card">
          <div className="card-label">Pending Review</div>
          <div className="card-value">{loading ? "—" : metrics?.pendingCount ?? 0}</div>
        </div>
        <div className="card">
          <div className="card-label">Approved Pool</div>
          <div className="card-value">{loading ? "—" : metrics?.approvedCount ?? 0}</div>
        </div>
        <div className="card">
          <div className="card-label">Rejected</div>
          <div className="card-value">{loading ? "—" : metrics?.rejectedCount ?? 0}</div>
        </div>
        <div className="card">
          <div className="card-label">Generated Papers</div>
          <div className="card-value">{loading ? "—" : metrics?.paperCount ?? 0}</div>
        </div>
        <div className="card">
          <div className="card-label">Paper Batches</div>
          <div className="card-value">{loading ? "—" : batches.length}</div>
        </div>
      </div>

      {/* Visually separated Sensitive Key Authorization Status */}
      <div className="panel security-zone">
        <div className="panel-header">
          <div>
            <h3 className="panel-title">Sensitive Key Authorization & Release Status</h3>
            <p className="page-subtitle">
              Shamir Secret Sharing ({roster?.threshold ?? 3}-of-{roster?.total_shares ?? 5} threshold required;
              no single Admin can reconstruct the master key independently)
            </p>
          </div>
          <Link to="/admin/release" className="btn btn-primary btn-sm">
            Open Key Release Console
          </Link>
        </div>

        {loading ? (
          <p>Loading cryptographic authorization state...</p>
        ) : (
          <>
            <p>
              <strong>Ceremony Status:</strong>{" "}
              <span className={roster?.initialized ? "badge badge-approved" : "badge badge-rejected"}>
                {roster?.initialized ? "3-OF-5 ACTIVE" : "NOT INITIALIZED"}
              </span>{" "}
              | <strong>Authorized Custodians:</strong>{" "}
              {roster?.custodians.map((c) => c.username).join(", ") || "None"}
            </p>
            {sessions.length === 0 ? (
              <p>No active or historical key release sessions yet.</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Centre</th>
                      <th>Paper</th>
                      <th>Shares Collected</th>
                      <th>Threshold Status</th>
                      <th>Session State</th>
                    </tr>
                  </thead>
                  <tbody>
                    {sessions.map((s) => (
                      <tr key={s.session_uid}>
                        <td className="mono">{s.centre_code}</td>
                        <td className="mono">Paper #{s.paper_id}</td>
                        <td className="mono">
                          {s.shares_collected} / {s.total_custodians}
                        </td>
                        <td>
                          <span
                            className={
                              s.threshold_reached ? "badge badge-approved" : "badge badge-pending"
                            }
                          >
                            {s.threshold_reached ? "3-OF-5 THRESHOLD REACHED" : "AWAITING SHARES"}
                          </span>
                        </td>
                        <td>
                          <span className="badge badge-neutral">{s.status}</span>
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
          <h3 className="panel-title">Pending Review Queue</h3>
          <Link to="/admin/questions">Open Question Bank</Link>
        </div>
        {loading ? (
          <p>Loading pending queue...</p>
        ) : pendingQuestions.length === 0 ? (
          <p>No pending questions awaiting review.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Setter</th>
                  <th>Topic</th>
                  <th>Question</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {pendingQuestions.map((q) => (
                  <tr key={q.id}>
                    <td>{q.setter_username}</td>
                    <td>{q.topic_name}</td>
                    <td>{q.text}</td>
                    <td>
                      <StatusBadge status={q.status} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="panel">
        <div className="panel-header">
          <h3 className="panel-title">Recent Examination Papers</h3>
          <Link to="/admin/papers">Open Paper Generator</Link>
        </div>
        {loading ? (
          <p>Loading papers...</p>
        ) : papers.length === 0 ? (
          <p>No examination papers generated yet.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Paper</th>
                  <th>Seed</th>
                  <th>SHA-256 Fingerprint</th>
                  <th>Created</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {papers.map((p) => (
                  <tr key={p.id}>
                    <td className="mono">#{p.id}</td>
                    <td className="mono">{p.random_seed}</td>
                    <td className="mono">{p.fingerprint_sha256.slice(0, 24)}...</td>
                    <td>{new Date(p.created_at).toLocaleString()}</td>
                    <td>
                      <Link to={`/admin/papers/${p.id}`} className="btn btn-sm">
                        Inspect & Verify
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="panel">
        <div className="panel-header">
          <h3 className="panel-title">Recent Security Audit Events</h3>
          <div className="actions-row">
            <span className={chainValid ? "badge badge-approved" : "badge badge-rejected"}>
              {chainValid ? "AUDIT CHAIN VERIFIED" : "AUDIT CHAIN BROKEN"}
            </span>
            <Link to="/admin/audit">View All Logs</Link>
          </div>
        </div>
        {loading ? (
          <p>Loading audit events...</p>
        ) : auditEvents.length === 0 ? (
          <p>No audit events recorded yet.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Event</th>
                  <th>Actor</th>
                  <th>Target</th>
                  <th>Timestamp (UTC)</th>
                </tr>
              </thead>
              <tbody>
                {auditEvents.map((ev, idx) => (
                  <tr key={`${ev.event_hash}-${idx}`}>
                    <td className="mono">{ev.event_type}</td>
                    <td>{ev.actor_username}</td>
                    <td className="mono">
                      {ev.target_type}: {ev.target_ref}
                    </td>
                    <td className="mono">{ev.created_at}</td>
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
