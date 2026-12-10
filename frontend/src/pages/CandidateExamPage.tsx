import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  ApiError,
  candidateLogout,
  fetchCandidateQuestion,
  fetchCandidateShareConfig,
  fetchCandidateState,
  saveCandidateAnswer,
  submitCandidateExam,
} from "../api/client";
import type {
  CandidateExamState,
  CandidateQuestion,
  CandidateSubmitResponse,
} from "../api/types";
import { QuestionShareAction } from "../components/QuestionShareAction";

function makeReqId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `req-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

function formatTimer(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const hrs = Math.floor(s / 3600);
  const mins = Math.floor((s % 3600) / 60);
  const secs = s % 60;
  return `${String(hrs).padStart(2, "0")}:${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export function CandidateExamPage() {
  const navigate = useNavigate();

  const [examState, setExamState] = useState<CandidateExamState | null>(null);
  const [question, setQuestion] = useState<CandidateQuestion | null>(null);
  const [currentIndex, setCurrentIndex] = useState(0);
  const [displayRemaining, setDisplayRemaining] = useState(0);
  const [saveIndicator, setSaveIndicator] = useState<string>("Idle");
  const [submission, setSubmission] = useState<CandidateSubmitResponse | null>(null);
  const [confirmSubmit, setConfirmSubmit] = useState(false);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [candidateShareEnabled, setCandidateShareEnabled] = useState(false);
  const revMapRef = useRef<Record<string, number>>({});

  const loadQuestion = useCallback(async (idx: number) => {
    setError(null);
    try {
      const q = await fetchCandidateQuestion(idx);
      setQuestion(q);
      setCurrentIndex(q.question_index);
      setDisplayRemaining(q.remaining_seconds);
      revMapRef.current[q.question_ref] = Math.max(
        revMapRef.current[q.question_ref] ?? 0,
        q.revision
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load question");
    }
  }, []);

  useEffect(() => {
    void (async () => {
      setLoading(true);
      try {
        const [st, shareCfg] = await Promise.all([
          fetchCandidateState(),
          fetchCandidateShareConfig().catch(() => ({ candidate_share_enabled: false })),
        ]);
        setCandidateShareEnabled(Boolean(shareCfg.candidate_share_enabled));
        setExamState(st);
        setDisplayRemaining(st.remaining_seconds);
        revMapRef.current = { ...st.current_revisions };
        if (st.status !== "SUBMITTED" && st.total_questions > 0) {
          await loadQuestion(0);
        }
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          navigate("/cbt/login", { replace: true });
          return;
        }
        setError(err instanceof ApiError ? err.message : "Failed to initialize exam session");
      } finally {
        setLoading(false);
      }
    })();
  }, [loadQuestion, navigate]);

  // Display-only 1-second tick synced from server responses on every fetch/save
  useEffect(() => {
    if (!examState || examState.status === "SUBMITTED" || submission) return;
    const timer = window.setInterval(() => {
      setDisplayRemaining((prev) => (prev > 0 ? prev - 1 : 0));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [examState, submission]);

  const handleSelectOption = async (slotIndex: number) => {
    if (!question || !examState || examState.status === "SUBMITTED") return;
    const nextRevision = (revMapRef.current[question.question_ref] ?? question.revision) + 1;
    revMapRef.current[question.question_ref] = nextRevision;
    setSaveIndicator("Autosaving...");
    setError(null);
    setQuestion({ ...question, selected_slot_index: slotIndex, revision: nextRevision });

    try {
      const res = await saveCandidateAnswer({
        question_index: question.question_index,
        question_ref: question.question_ref,
        selected_slot_index: slotIndex,
        revision: nextRevision,
        client_request_id: makeReqId(),
      });
      setDisplayRemaining(res.remaining_seconds);
      setSaveIndicator(`Saved (rev #${res.revision})`);
      setExamState((prev) =>
        prev
          ? {
              ...prev,
              answered_indices: prev.answered_indices.includes(question.question_index)
                ? prev.answered_indices
                : [...prev.answered_indices, question.question_index].sort((a, b) => a - b),
            }
          : prev
      );
    } catch (err) {
      setSaveIndicator("Save failed");
      setError(err instanceof ApiError ? err.message : "Autosave failed");
    }
  };

  const handleFinalSubmit = async () => {
    setError(null);
    try {
      const res = await submitCandidateExam(makeReqId());
      setSubmission(res);
      setConfirmSubmit(false);
      setExamState((prev) =>
        prev
          ? {
              ...prev,
              status: "SUBMITTED",
              submitted_at: res.submitted_at,
              submission_receipt_code: res.receipt_code,
            }
          : prev
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Final submission failed");
    }
  };

  const handleLogout = async () => {
    try {
      await candidateLogout();
    } catch {
      // ignore
    }
    navigate("/cbt/login", { replace: true });
  };

  if (loading) {
    return (
      <div className="login-shell">
        <div className="panel">Loading offline exam terminal...</div>
      </div>
    );
  }

  return (
    <div style={{ padding: "24px", maxWidth: "960px", margin: "0 auto" }}>
      {examState && (
        <div className="panel" style={{ marginBottom: "16px" }}>
          <div className="panel-header">
            <div>
              <h2 className="page-title">{examState.session_title}</h2>
              <p className="page-subtitle">
                Candidate: <strong className="mono">{examState.roll_number}</strong> ({examState.full_name}) • Centre:{" "}
                <span className="mono">{examState.centre_code}</span>
              </p>
            </div>
            <div className="actions-row">
              <div className="stat-card" style={{ padding: "8px 14px" }}>
                <div className="stat-label">Server Time Remaining</div>
                <div className="stat-value mono">{formatTimer(displayRemaining)}</div>
              </div>
              <button type="button" className="btn" onClick={() => void handleLogout()}>
                Exit Terminal
              </button>
            </div>
          </div>
          <p className="page-subtitle">
            Autosave: <strong>{saveIndicator}</strong> • Answered: {examState.answered_indices.length} /{" "}
            {examState.total_questions}
          </p>
        </div>
      )}

      {error && (
        <div className="alert alert-error" role="alert">
          {error}
        </div>
      )}

      {examState?.status === "SUBMITTED" || submission ? (
        <div className="panel">
          <h3 className="panel-title">Examination Submitted</h3>
          <div className="alert alert-success" role="status">
            Your answers are locked and encrypted in the local centre backup. Receipt Code:{" "}
            <strong className="mono">
              {submission?.receipt_code ?? examState?.submission_receipt_code}
            </strong>
          </div>
        </div>
      ) : (
        question && (
          <>
            <div className="panel" style={{ marginBottom: "16px" }}>
              <div className="actions-row" style={{ flexWrap: "wrap", gap: "6px" }}>
                {Array.from({ length: question.total_questions }, (_, idx) => {
                  const answered = examState?.answered_indices.includes(idx);
                  return (
                    <button
                      key={idx}
                      type="button"
                      className={
                        idx === currentIndex
                          ? "btn btn-primary btn-sm"
                          : answered
                            ? "btn btn-sm"
                            : "btn btn-sm"
                      }
                      onClick={() => void loadQuestion(idx)}
                    >
                      Q{idx + 1} {answered ? "✓" : ""}
                    </button>
                  );
                })}
              </div>
            </div>

            <div className="panel">
              <div className="panel-header">
                <h3 className="panel-title">
                  Question {question.question_index + 1} of {question.total_questions} (
                  {question.topic_name})
                </h3>
                {candidateShareEnabled && (
                  <QuestionShareAction
                    questionPublicId={question.question_ref}
                    paperPublicId={undefined}
                    source="CANDIDATE_CLICK"
                    onLocked={() =>
                      setError("Paper locked pending leak-response review. Your saved answers are preserved.")
                    }
                  />
                )}
              </div>

              <p style={{ fontSize: "1.05rem", marginBottom: "16px" }}>{question.text}</p>

              <div style={{ display: "grid", gap: "10px", marginBottom: "20px" }}>
                {question.options.map((opt) => (
                  <label
                    key={opt.slot_index}
                    className="stat-card"
                    style={{
                      display: "flex",
                      alignItems: "center",
                      gap: "12px",
                      cursor: "pointer",
                      padding: "12px 16px",
                    }}
                  >
                    <input
                      type="radio"
                      name={`q_${question.question_ref}`}
                      checked={question.selected_slot_index === opt.slot_index}
                      onChange={() => void handleSelectOption(opt.slot_index)}
                    />
                    <span>
                      <strong className="mono">{opt.label}.</strong> {opt.text}
                    </span>
                  </label>
                ))}
              </div>

              <div className="actions-row" style={{ justifyContent: "space-between" }}>
                <div className="actions-row">
                  <button
                    type="button"
                    className="btn"
                    disabled={question.question_index <= 0}
                    onClick={() => void loadQuestion(question.question_index - 1)}
                  >
                    Previous
                  </button>
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={question.question_index >= question.total_questions - 1}
                    onClick={() => void loadQuestion(question.question_index + 1)}
                  >
                    Next Question
                  </button>
                </div>

                {!confirmSubmit ? (
                  <button
                    type="button"
                    className="btn btn-danger"
                    onClick={() => setConfirmSubmit(true)}
                  >
                    Submit Examination
                  </button>
                ) : (
                  <div className="actions-row">
                    <button
                      type="button"
                      className="btn btn-danger"
                      onClick={() => void handleFinalSubmit()}
                    >
                      Confirm Final Irreversible Submit
                    </button>
                    <button
                      type="button"
                      className="btn"
                      onClick={() => setConfirmSubmit(false)}
                    >
                      Cancel
                    </button>
                  </div>
                )}
              </div>
            </div>
          </>
        )
      )}
    </div>
  );
}
