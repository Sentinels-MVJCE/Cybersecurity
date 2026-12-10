import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, fetchMyQuestions } from "../api/client";
import type { PaginatedQuestions, Question } from "../api/types";
import { StatusBadge } from "../components/StatusBadge";

export function SetterDashboardPage() {
  const [data, setData] = useState<PaginatedQuestions | null>(null);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<Question | null>(null);

  const loadQuestions = useCallback(async (targetPage: number) => {
    setLoading(true);
    setError(null);
    try {
      const result = await fetchMyQuestions(targetPage, 20);
      setData(result);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load questions");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadQuestions(page);
  }, [loadQuestions, page]);

  const items = data?.items ?? [];
  const pendingCount = items.filter((q) => q.status === "PENDING").length;
  const approvedCount = items.filter((q) => q.status === "APPROVED").length;
  const rejectedCount = items.filter((q) => q.status === "REJECTED").length;

  return (
    <div>
      <div className="page-header">
        <div>
          <h2 className="page-title">Setter Dashboard</h2>
          <p className="page-subtitle">
            Track your authored questions, review feedback, and revise pending or rejected items.
          </p>
        </div>
        <Link to="/setter/submit" className="btn btn-primary">
          + Submit New Question
        </Link>
      </div>

      <div className="card-grid">
        <div className="card">
          <div className="card-label">Total Submitted</div>
          <div className="card-value">{data?.total ?? "—"}</div>
        </div>
        <div className="card">
          <div className="card-label">Pending (This Page)</div>
          <div className="card-value">{loading ? "—" : pendingCount}</div>
        </div>
        <div className="card">
          <div className="card-label">Approved (This Page)</div>
          <div className="card-value">{loading ? "—" : approvedCount}</div>
        </div>
        <div className="card">
          <div className="card-label">Rejected (This Page)</div>
          <div className="card-value">{loading ? "—" : rejectedCount}</div>
        </div>
      </div>

      {error && (
        <div className="alert alert-error" role="alert">
          {error}
        </div>
      )}

      {selected && (
        <div className="panel">
          <div className="panel-header">
            <h3 className="panel-title">Question #{selected.id} Detail</h3>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => setSelected(null)}
            >
              Close
            </button>
          </div>
          <p>{selected.text}</p>
          <ul>
            <li>A: {selected.option_a}</li>
            <li>B: {selected.option_b}</li>
            <li>C: {selected.option_c}</li>
            <li>D: {selected.option_d}</li>
          </ul>
          <p>
            <strong>Correct Option:</strong> {selected.correct_option} |{" "}
            <strong>Status:</strong> <StatusBadge status={selected.status} />
          </p>
          {selected.rejection_reason && (
            <div className="alert alert-error">
              <strong>Rejection Reason:</strong> {selected.rejection_reason}
            </div>
          )}
        </div>
      )}

      <div className="panel">
        <div className="panel-header">
          <h3 className="panel-title">My Questions</h3>
        </div>

        {loading ? (
          <p>Loading your question bank...</p>
        ) : items.length === 0 ? (
          <p>You have not submitted any questions yet.</p>
        ) : (
          <>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>ID</th>
                    <th>Topic</th>
                    <th>Difficulty</th>
                    <th>Question</th>
                    <th>Status</th>
                    <th>Rejection Reason</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((q) => (
                    <tr key={q.id}>
                      <td className="mono">#{q.id}</td>
                      <td>{q.topic_name}</td>
                      <td>
                        <span className="badge badge-neutral">{q.difficulty}</span>
                      </td>
                      <td>{q.text}</td>
                      <td>
                        <StatusBadge status={q.status} />
                      </td>
                      <td>{q.rejection_reason ?? "—"}</td>
                      <td>
                        <div className="actions-row">
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() => setSelected(q)}
                          >
                            View
                          </button>
                          {q.status !== "APPROVED" ? (
                            <Link
                              to={`/setter/questions/${q.id}/edit`}
                              className="btn btn-sm btn-primary"
                            >
                              Edit
                            </Link>
                          ) : (
                            <span className="badge badge-neutral">Immutable</span>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="pagination">
              <span>
                Page {data?.page ?? 1} of {data?.total_pages ?? 1} ({data?.total ?? 0} total)
              </span>
              <div className="actions-row">
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={page <= 1}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                >
                  Previous
                </button>
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={!data || page >= data.total_pages}
                  onClick={() => setPage((p) => p + 1)}
                >
                  Next
                </button>
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
