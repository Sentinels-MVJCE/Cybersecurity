import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  ApiError,
  fetchAdminQuestions,
  fetchAuditLogs,
  fetchKeyCustodianRoster,
  fetchKeyReleaseSessions,
  fetchPaperBatches,
  fetchPapers,
} from "../api/client";
import type {
  AuditLogEntry,
  KeyCustodianRoster,
  KeyReleaseSession,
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
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    async function load() {
      setLoading(true);
      setError(null);
      try {
        const [allQ, pendingQ, approvedQ, rejectedQ, paperList, batchList, keyRoster, keySessions, logs] =
          await Promise.all([
            fetchAdminQuestions({ page: 1, pageSize: 1 }),
            fetchAdminQuestions({ status: "PENDING", page: 1, pageSize: 5 }),
            fetchAdminQuestions({ status: "APPROVED", page: 1, pageSize: 1 }),
            fetchAdminQuestions({ status: "REJECTED", page: 1, pageSize: 1 }),
            fetchPapers(),
            fetchPaperBatches(),
            fetchKeyCustodianRoster(),
            fetchKeyReleaseSessions(),
            fetchAuditLogs(1, 5),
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
