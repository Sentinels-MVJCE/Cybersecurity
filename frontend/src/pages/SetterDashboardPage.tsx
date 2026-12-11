import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  ApiError,
  fetchMyQuestions,
  fetchSetterReplacementRequests,
} from "../api/client";
import type {
  PaginatedSetterQuestions,
  SetterQuestion,
  SetterReplacementRequest,
} from "../api/types";
import { QuestionShareAction } from "../components/QuestionShareAction";
import { StatusBadge } from "../components/StatusBadge";

export function SetterDashboardPage() {
  const navigate = useNavigate();
  const [data, setData] = useState<PaginatedSetterQuestions | null>(null);
  const [replacementRequests, setReplacementRequests] = useState<SetterReplacementRequest[]>([]);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<SetterQuestion | null>(null);

  const loadQuestions = useCallback(async (targetPage: number, silent = false) => {
    if (!silent) setLoading(true);
    setError(null);
    try {
      const [result, reqs] = await Promise.all([
        fetchMyQuestions(targetPage, 20),
        fetchSetterReplacementRequests().catch(() => [] as SetterReplacementRequest[]),
      ]);
      setData(result);
      setReplacementRequests(reqs);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load questions");
    } finally {
      if (!silent) setLoading(false);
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
            Track your submitted questions, review status, and revise pending or rejected items.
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
          <div className="card-label">Pending Review</div>
          <div className="card-value">{loading ? "—" : pendingCount}</div>
        </div>
        <div className="card">
          <div className="card-label">Approved</div>
          <div className="card-value">{loading ? "—" : approvedCount}</div>
        </div>
        <div className="card">
          <div className="card-label">Rejected</div>
          <div className="card-value">{loading ? "—" : rejectedCount}</div>
        </div>
      </div>

      {error && (
        <div className="alert alert-error" role="alert">
          {error}
        </div>
      )}

      {replacementRequests.length > 0 && (
        <div className="panel">
          <div className="panel-header">
            <h3 className="panel-title">
              Replacement Requests ({replacementRequests.filter((r) => r.status === "OPEN").length}{" "}
              Open)
            </h3>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Recovery Case</th>
                  <th>Topic</th>
                  <th>Difficulty</th>
                  <th>Instructions</th>
                  <th>Status</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {replacementRequests.map((req) => (
                  <tr key={req.public_id}>
                    <td>{req.recovery_case_reference}</td>
                    <td>{req.topic_name}</td>
                    <td>
                      <span className="badge badge-neutral">{req.required_difficulty}</span>
                    </td>
                    <td>{req.note ?? "Provide a distinct replacement question."}</td>
                    <td>
                      <span className="badge badge-neutral">{req.status}</span>
                    </td>
                    <td>
                      {req.status === "OPEN" || req.status === "REJECTED" ? (
                        <button
                          type="button"
                          className="btn btn-sm btn-primary"
                          onClick={() =>
                            navigate("/setter/submit", {
                              state: {
                                recoveryCasePublicId: req.recovery_case_public_id,
                                replacesQuestionPublicId: req.compromised_question_public_id,
                                presetTopicId: req.topic_id,
                                presetDifficulty: req.required_difficulty,
                              },
                            })
                          }
                        >
                          Create Replacement Question
                        </button>
                      ) : (
                        <span className="badge badge-neutral">{req.status}</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {selected && (
        <div className="panel">
          <div className="panel-header">
            <h3 className="panel-title">
              Question Detail — {selected.topic_name} ({selected.difficulty})
            </h3>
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
            <strong>Status:</strong> <StatusBadge status={selected.status} /> |{" "}
            <strong>Submitted:</strong> {new Date(selected.created_at).toLocaleString()}
          </p>
          {selected.rejection_reason && (
            <div className="alert alert-error">
              <strong>Rejection Reason:</strong> {selected.rejection_reason}
            </div>
          )}
          {selected.security_status && selected.security_status !== "ACTIVE" && (
            <div className="alert alert-error" role="status">
              <strong>Security Status ({selected.security_status}):</strong>{" "}
              {selected.security_restriction_message ??
                "This question is unavailable for examination generation due to a security restriction. Contact Admin if you believe this is an error."}
            </div>
          )}
        </div>
      )}

      <div className="panel">
        <div className="panel-header">
          <h3 className="panel-title">My Questions</h3>
        </div>

        {loading ? (
          <p>Loading your questions...</p>
        ) : items.length === 0 ? (
          <p>You have not submitted any questions yet.</p>
        ) : (
          <>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Setter ID / Ref</th>
                    <th>Topic</th>
                    <th>Difficulty</th>
                    <th>Question</th>
                    <th>Status</th>
                    <th>Submitted</th>
                    <th>Rejection Reason</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((q) => (
                    <tr key={q.public_id}>
                      <td className="mono">
                        {q.setter_username && <div>{q.setter_username}</div>}
                        <small>ref-{q.public_id.slice(-6)}</small>
                      </td>
                      <td>{q.topic_name}</td>
                      <td>
                        <span className="badge badge-neutral">{q.difficulty}</span>
                      </td>
                      <td>{q.text}</td>
                      <td>
                        <StatusBadge status={q.status} />
                        {q.replacement_workflow_status && (
                          <div style={{ marginTop: "0.25rem" }}>
                            <span className="badge badge-neutral">
                              Replacement: {q.replacement_workflow_status}
                            </span>
                          </div>
                        )}
                        {q.security_status && q.security_status !== "ACTIVE" && (
                          <div style={{ marginTop: "0.25rem" }}>
                            <span className="badge badge-rejected">{q.security_status}</span>
                            {q.security_restriction_message && (
                              <div className="page-subtitle" style={{ marginTop: "0.25rem" }}>
                                {q.security_restriction_message}
                              </div>
                            )}
                          </div>
                        )}
                      </td>
                      <td>{new Date(q.created_at).toLocaleDateString()}</td>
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
                          {q.security_status &&
                          q.security_status !== "ACTIVE" ? (
                            q.security_status === "QUARANTINED" ||
                            q.security_status === "PERMANENTLY_BLOCKED" ||
                            q.security_status === "SUSPECTED" ||
                            q.status === "LEAKED" ? (
                              <button
                                type="button"
                                className="btn btn-sm btn-primary"
                                onClick={() =>
                                  navigate("/setter/submit", {
                                    state: {
                                      replacesQuestionPublicId: q.public_id,
                                      presetTopicId: q.topic_id,
                                      presetDifficulty: q.difficulty,
                                    },
                                  })
                                }
                              >
                                Create Replacement Question
                              </button>
                            ) : (
                              <span className="badge badge-neutral">Restricted</span>
                            )
                          ) : q.status === "PENDING" || q.status === "REJECTED" ? (
                            <button
                              type="button"
                              className="btn btn-sm btn-primary"
                              onClick={() =>
                                navigate("/setter/edit", {
                                  state: { questionRef: q.public_id },
                                })
                              }
                            >
                              Edit
                            </button>
                          ) : q.status === "LEAKED" ? (
                            <button
                              type="button"
                              className="btn btn-sm btn-primary"
                              onClick={() =>
                                navigate("/setter/submit", {
                                  state: { replacesQuestionPublicId: q.public_id },
                                })
                              }
                            >
                              Submit Replacement
                            </button>
                          ) : (
                            <span className="badge badge-neutral">
                              {q.status === "LOCKED" ? "Locked" : "Immutable"}
                            </span>
                          )}
                          <QuestionShareAction
                            questionPublicId={q.public_id}
                            source="SHARE_CLICK"
                            onLocked={() => void loadQuestions(page, true)}
                          />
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
