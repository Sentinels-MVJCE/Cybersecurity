import { useCallback, useEffect, useState } from "react";
import {
  ApiError,
  approveQuestion,
  fetchAdminQuestionDetail,
  fetchAdminQuestions,
  fetchAdminSetters,
  fetchTopics,
  rejectQuestion,
} from "../api/client";
import type {
  PaginatedQuestions,
  Question,
  QuestionStatus,
  SetterSummary,
  Topic,
} from "../api/types";
import { QuestionShareAction } from "../components/QuestionShareAction";
import { StatusBadge } from "../components/StatusBadge";

export function QuestionBankPage() {
  const [topics, setTopics] = useState<Topic[]>([]);
  const [setters, setSetters] = useState<SetterSummary[]>([]);
  const [topicFilter, setTopicFilter] = useState<string>("");
  const [setterFilter, setSetterFilter] = useState<string>("");
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [page, setPage] = useState(1);

  const [data, setData] = useState<PaginatedQuestions | null>(null);
  const [selected, setSelected] = useState<Question | null>(null);
  const [rejectReason, setRejectReason] = useState("");
  const [loading, setLoading] = useState(true);
  const [actionBusy, setActionBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    void Promise.all([fetchTopics(), fetchAdminSetters()])
      .then(([topicList, setterList]) => {
        setTopics(topicList);
        setSetters(setterList);
      })
      .catch(() => {
        // Handled when loading table
      });
  }, []);

  const loadQuestions = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    setError(null);
    try {
      const res = await fetchAdminQuestions({
        topicId: topicFilter ? Number(topicFilter) : undefined,
        setterUsername: setterFilter || undefined,
        status: statusFilter ? (statusFilter as QuestionStatus) : undefined,
        page,
        pageSize: 10,
      });
      setData(res);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to fetch questions");
    } finally {
      if (!silent) setLoading(false);
    }
  }, [page, setterFilter, statusFilter, topicFilter]);

  useEffect(() => {
    void loadQuestions();
  }, [loadQuestions]);

  const handleInspect = async (questionId: number) => {
    setError(null);
    setNotice(null);
    setRejectReason("");
    try {
      const detail = await fetchAdminQuestionDetail(questionId);
      setSelected(detail);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load question detail");
    }
  };

  const handleApprove = async (questionId: number) => {
    setActionBusy(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await approveQuestion(questionId);
      setSelected(updated);
      setNotice(`Question #${questionId} approved and locked.`);
      await loadQuestions();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Approval failed");
    } finally {
      setActionBusy(false);
    }
  };

  const handleReject = async (questionId: number) => {
    setActionBusy(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await rejectQuestion(questionId, rejectReason);
      setSelected(updated);
      setRejectReason("");
      setNotice(`Question #${questionId} rejected.`);
      await loadQuestions();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Rejection failed");
    } finally {
      setActionBusy(false);
    }
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <h2 className="page-title">Question Bank</h2>
          <p className="page-subtitle">
            Filter all submitted questions, inspect integrity hashes, and approve or reject submissions.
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

      {selected && (
        <div className="panel">
          <div className="panel-header">
            <h3 className="panel-title">
              Question #{selected.id} — {selected.topic_name} ({selected.difficulty})
            </h3>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => setSelected(null)}
            >
              Close Detail
            </button>
          </div>
          <p>{selected.text}</p>
          <ul>
            <li>
              <strong>A:</strong> {selected.option_a}{" "}
              {selected.correct_option === "A" && <span className="badge badge-approved">CORRECT</span>}
            </li>
            <li>
              <strong>B:</strong> {selected.option_b}{" "}
              {selected.correct_option === "B" && <span className="badge badge-approved">CORRECT</span>}
            </li>
            <li>
              <strong>C:</strong> {selected.option_c}{" "}
              {selected.correct_option === "C" && <span className="badge badge-approved">CORRECT</span>}
            </li>
            <li>
              <strong>D:</strong> {selected.option_d}{" "}
              {selected.correct_option === "D" && <span className="badge badge-approved">CORRECT</span>}
            </li>
          </ul>
          <p>
            <strong>Author:</strong> {selected.author_username ?? selected.setter_username} (
            <span className="badge badge-neutral">{selected.created_via ?? "SETTER"}</span>) |{" "}
            <strong>Setter:</strong> {selected.setter_username} |{" "}
            <strong>Status:</strong> <StatusBadge status={selected.status} />
            {selected.reviewer_username && (
              <>
                {" "}
                | <strong>Reviewer:</strong> {selected.reviewer_username}
              </>
            )}
          </p>
          {selected.acting_session_id && (
            <p className="mono" style={{ fontSize: "0.85rem" }}>
              <strong>Session:</strong> {selected.acting_session_id} |{" "}
              <strong>IP:</strong> {selected.source_ip ?? "—"} |{" "}
              <strong>Device Hint:</strong> {selected.device_fingerprint ?? "—"}
            </p>
          )}
          <p className="mono">
            <strong>Normalized SHA-256:</strong> {selected.normalized_hash}
          </p>
          {selected.rejection_reason && (
            <div className="alert alert-error">
              <strong>Rejection Reason:</strong> {selected.rejection_reason}
            </div>
          )}

          {selected.status === "PENDING" && (
            <div className="form-grid" style={{ marginTop: 14 }}>
              <div className="actions-row">
                <button
                  type="button"
                  className="btn btn-success"
                  disabled={actionBusy}
                  onClick={() => void handleApprove(selected.id)}
                >
                  Approve Question
                </button>
              </div>
              <div className="field">
                <label htmlFor="reject_reason">Rejection Reason (required to reject)</label>
                <div className="actions-row">
                  <input
                    id="reject_reason"
                    className="input"
                    style={{ maxWidth: 460 }}
                    placeholder="Explain what needs correction..."
                    value={rejectReason}
                    onChange={(e) => setRejectReason(e.target.value)}
                  />
                  <button
                    type="button"
                    className="btn btn-danger"
                    disabled={actionBusy || rejectReason.trim().length < 3}
                    onClick={() => void handleReject(selected.id)}
                  >
                    Reject Question
                  </button>
                </div>
              </div>
            </div>
          )}
        </div>
      )}

      <div className="panel">
        <div className="filter-bar">
          <div className="field">
            <label htmlFor="filter_topic">Topic</label>
            <select
              id="filter_topic"
              className="select"
              value={topicFilter}
              onChange={(e) => {
                setTopicFilter(e.target.value);
                setPage(1);
              }}
            >
              <option value="">All Topics</option>
              {topics.map((t) => (
                <option key={t.id} value={t.id}>
                  {t.name}
                </option>
              ))}
            </select>
          </div>

          <div className="field">
            <label htmlFor="filter_setter">Setter</label>
            <select
              id="filter_setter"
              className="select"
              value={setterFilter}
              onChange={(e) => {
                setSetterFilter(e.target.value);
                setPage(1);
              }}
            >
              <option value="">All Setters</option>
              {setters.map((s) => (
                <option key={s.username} value={s.username}>
                  {s.username} {!s.is_active ? "(Inactive)" : ""}
                </option>
              ))}
            </select>
          </div>

          <div className="field">
            <label htmlFor="filter_status">Status</label>
            <select
              id="filter_status"
              className="select"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value);
                setPage(1);
              }}
            >
              <option value="">All Statuses</option>
              <option value="PENDING">PENDING</option>
              <option value="APPROVED">APPROVED</option>
              <option value="REJECTED">REJECTED</option>
              <option value="LOCKED">LOCKED</option>
              <option value="LEAKED">LEAKED</option>
            </select>
          </div>

          <button
            type="button"
            className="btn"
            onClick={() => {
              setTopicFilter("");
              setSetterFilter("");
              setStatusFilter("");
              setPage(1);
            }}
          >
            Reset Filters
          </button>
        </div>

        {loading ? (
          <p>Loading questions...</p>
        ) : !data || data.items.length === 0 ? (
          <p>No questions match the current filters.</p>
        ) : (
          <>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>ID</th>
                    <th>Author / Via</th>
                    <th>Topic</th>
                    <th>Difficulty</th>
                    <th>Question</th>
                    <th>Status</th>
                    <th>Action</th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((q) => (
                    <tr key={q.id}>
                      <td className="mono">
                        <div>#{q.id}</div>
                        <small>{q.public_id}</small>
                      </td>
                      <td>
                        <div>
                          Setter: <code>{q.setter_username}</code>
                        </div>
                        {q.author_username && q.author_username !== q.setter_username && (
                          <small>Actor: {q.author_username}</small>
                        )}
                        <div>
                          <span className="badge badge-neutral">{q.created_via ?? "SETTER"}</span>
                        </div>
                      </td>
                      <td>{q.topic_name}</td>
                      <td>
                        <span className="badge badge-neutral">{q.difficulty}</span>
                      </td>
                      <td>{q.text}</td>
                      <td>
                        <StatusBadge status={q.status} />
                      </td>
                      <td>
                        <div className="actions-row">
                          <button
                            type="button"
                            className="btn btn-sm btn-primary"
                            onClick={() => void handleInspect(q.id)}
                          >
                            Inspect / Review
                          </button>
                          <QuestionShareAction
                            questionPublicId={q.public_id}
                            source="SHARE_CLICK"
                            onLocked={() => void loadQuestions(true)}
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
                Page {data.page} of {data.total_pages} ({data.total} total)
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
                  disabled={page >= data.total_pages}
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
