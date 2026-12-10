import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, fetchAdminQuestions, fetchPapers } from "../api/client";
import type { PaperSummary, Question } from "../api/types";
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
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    async function load() {
      setLoading(true);
      setError(null);
      try {
        const [allQ, pendingQ, approvedQ, rejectedQ, paperList] = await Promise.all([
          fetchAdminQuestions({ page: 1, pageSize: 1 }),
          fetchAdminQuestions({ status: "PENDING", page: 1, pageSize: 5 }),
          fetchAdminQuestions({ status: "APPROVED", page: 1, pageSize: 1 }),
          fetchAdminQuestions({ status: "REJECTED", page: 1, pageSize: 1 }),
          fetchPapers(),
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
          <h2 className="page-title">Admin Dashboard</h2>
          <p className="page-subtitle">
            Monitor question-bank readiness, pending reviews, and generated examination papers.
          </p>
        </div>
        <div className="actions-row">
          <Link to="/admin/questions" className="btn">
            Review Question Bank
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
                  <th>ID</th>
                  <th>Setter</th>
                  <th>Topic</th>
                  <th>Question</th>
                  <th>Status</th>
                </tr>
              </thead>
              <tbody>
                {pendingQuestions.map((q) => (
                  <tr key={q.id}>
                    <td className="mono">#{q.id}</td>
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
                  <th>Paper ID</th>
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
    </div>
  );
}
