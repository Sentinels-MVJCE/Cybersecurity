import { useEffect, useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import {
  ApiError,
  createQuestion,
  createTopic,
  fetchSetterQuestion,
  fetchTopics,
  submitReplacementQuestion,
  updateSetterQuestion,
} from "../api/client";
import type { CorrectOption, Difficulty, Topic } from "../api/types";

interface EditLocationState {
  questionRef?: string;
  replacesQuestionPublicId?: string;
  recoveryCasePublicId?: string;
  presetTopicId?: number;
  presetDifficulty?: Difficulty;
}

export function QuestionSubmissionPage() {
  const location = useLocation();
  const state = (location.state as EditLocationState | null) ?? null;
  const questionRef = state?.questionRef ?? null;
  const isEdit = Boolean(questionRef);
  const navigate = useNavigate();

  const [topics, setTopics] = useState<Topic[]>([]);
  const [topicId, setTopicId] = useState<string>(
    state?.presetTopicId ? String(state.presetTopicId) : ""
  );
  const [difficulty, setDifficulty] = useState<Difficulty>(
    state?.presetDifficulty ?? "MEDIUM"
  );
  const [text, setText] = useState("");
  const [optionA, setOptionA] = useState("");
  const [optionB, setOptionB] = useState("");
  const [optionC, setOptionC] = useState("");
  const [optionD, setOptionD] = useState("");
  const [correctOption, setCorrectOption] = useState<CorrectOption>("A");
  const [replacesQuestionPublicId, setReplacesQuestionPublicId] = useState<string>(
    state?.replacesQuestionPublicId ?? ""
  );
  const [recoveryCasePublicId, setRecoveryCasePublicId] = useState<string>(
    state?.recoveryCasePublicId ?? ""
  );

  // Inline topic creation state
  const [showNewTopic, setShowNewTopic] = useState(false);
  const [newTopicName, setNewTopicName] = useState("");
  const [creatingTopic, setCreatingTopic] = useState(false);
  const [topicError, setTopicError] = useState<string | null>(null);
  const [topicNotice, setTopicNotice] = useState<string | null>(null);

  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [success, setSuccess] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    async function load() {
      setLoading(true);
      setError(null);
      try {
        const topicList = await fetchTopics();
        if (!active) return;
        setTopics(topicList);
        if (topicList.length > 0 && !isEdit && !state?.presetTopicId) {
          setTopicId(String(topicList[0].id));
        }

        if (isEdit && questionRef) {
          const q = await fetchSetterQuestion(questionRef);
          if (!active) return;
          setTopicId(String(q.topic_id));
          setDifficulty(q.difficulty);
          setText(q.text);
          setOptionA(q.option_a);
          setOptionB(q.option_b);
          setOptionC(q.option_c);
          setOptionD(q.option_d);
          setCorrectOption(q.correct_option);
        }
      } catch (err) {
        if (active) {
          setError(err instanceof ApiError ? err.message : "Failed to load form data");
        }
      } finally {
        if (active) setLoading(false);
      }
    }
    void load();
    return () => {
      active = false;
    };
  }, [isEdit, questionRef]);

  const handleCreateTopic = async () => {
    const trimmed = newTopicName.trim().replace(/\s+/g, " ");
    setTopicError(null);
    setTopicNotice(null);
    if (trimmed.length < 2) {
      setTopicError("Topic name must be at least 2 characters.");
      return;
    }
    if (trimmed.length > 100) {
      setTopicError("Topic name must not exceed 100 characters.");
      return;
    }

    setCreatingTopic(true);
    try {
      const created = await createTopic(trimmed);
      setTopics((prev) =>
        [...prev, created].sort((a, b) => a.name.localeCompare(b.name))
      );
      setTopicId(String(created.id));
      setNewTopicName("");
      setShowNewTopic(false);
      setTopicNotice(`Topic "${created.name}" created and selected.`);
    } catch (err) {
      setTopicError(err instanceof ApiError ? err.message : "Failed to create topic");
    } finally {
      setCreatingTopic(false);
    }
  };

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setFieldErrors({});
    setSuccess(null);
    setSubmitting(true);

    const payload = {
      topic_id: Number(topicId),
      difficulty,
      text,
      option_a: optionA,
      option_b: optionB,
      option_c: optionC,
      option_d: optionD,
      correct_option: correctOption,
      ...(!isEdit && replacesQuestionPublicId.trim()
        ? { replaces_question_public_id: replacesQuestionPublicId.trim() }
        : {}),
      ...(!isEdit && recoveryCasePublicId.trim()
        ? { recovery_case_public_id: recoveryCasePublicId.trim() }
        : {}),
    };

    try {
      if (isEdit && questionRef) {
        await updateSetterQuestion(questionRef, payload);
        setSuccess("Question updated and returned to PENDING review.");
        setTimeout(() => navigate("/setter"), 400);
      } else if (recoveryCasePublicId.trim()) {
        await submitReplacementQuestion(payload);
        setSuccess(
          "Replacement question submitted with status PENDING_APPROVAL for admin review."
        );
        setText("");
        setOptionA("");
        setOptionB("");
        setOptionC("");
        setOptionD("");
        setCorrectOption("A");
        setReplacesQuestionPublicId("");
        setRecoveryCasePublicId("");
      } else {
        await createQuestion(payload);
        setSuccess("Question submitted with status PENDING for admin review.");
        setText("");
        setOptionA("");
        setOptionB("");
        setOptionC("");
        setOptionD("");
        setCorrectOption("A");
        setReplacesQuestionPublicId("");
      }
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
        setFieldErrors(err.fieldErrors);
      } else {
        setError("Submission failed. Please verify your inputs.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <h2 className="page-title">
            {isEdit ? "Revise Question" : "Submit Question"}
          </h2>
          <p className="page-subtitle">
            {isEdit
              ? "Revising a PENDING or REJECTED question returns it to PENDING status."
              : "Select an existing topic or create a new topic, then submit your question for review."}
          </p>
        </div>
        <Link to="/setter" className="btn">
          Back to Dashboard
        </Link>
      </div>

      {error && (
        <div className="alert alert-error" role="alert">
          {error}
        </div>
      )}
      {success && (
        <div className="alert alert-success" role="status">
          {success}
        </div>
      )}
      {topicNotice && (
        <div className="alert alert-info" role="status">
          {topicNotice}
        </div>
      )}
      {!isEdit && (recoveryCasePublicId || replacesQuestionPublicId) && (
        <div className="alert alert-info" role="status">
          <strong>Creating Replacement Question</strong>{" "}
          {recoveryCasePublicId ? `(Recovery Case: ${recoveryCasePublicId})` : ""} — Must
          match the original topic and difficulty and pass duplicate/similarity screening.
          An administrator must explicitly approve the replacement before paper regeneration.
        </div>
      )}

      <div className="panel">
        {loading ? (
          <p>Loading question form...</p>
        ) : (
          <form className="form-grid" onSubmit={(e) => void handleSubmit(e)}>
            <div className="form-row-2">
              <div className="field">
                <label htmlFor="topic_id">Examination Topic</label>
                <div className="actions-row">
                  <select
                    id="topic_id"
                    className="select"
                    style={{ flex: 1 }}
                    value={topicId}
                    onChange={(e) => setTopicId(e.target.value)}
                    required
                  >
                    {topics.map((t) => (
                      <option key={t.id} value={t.id}>
                        {t.name}
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    className="btn"
                    onClick={() => {
                      setShowNewTopic((v) => !v);
                      setTopicError(null);
                    }}
                  >
                    {showNewTopic ? "Cancel" : "Create new topic"}
                  </button>
                </div>
                {fieldErrors.topic_id && (
                  <span className="field-error">{fieldErrors.topic_id}</span>
                )}
              </div>

              <div className="field">
                <label htmlFor="difficulty">Difficulty</label>
                <select
                  id="difficulty"
                  className="select"
                  value={difficulty}
                  onChange={(e) => setDifficulty(e.target.value as Difficulty)}
                >
                  <option value="EASY">EASY</option>
                  <option value="MEDIUM">MEDIUM</option>
                  <option value="HARD">HARD</option>
                </select>
                {fieldErrors.difficulty && (
                  <span className="field-error">{fieldErrors.difficulty}</span>
                )}
              </div>
            </div>

            {showNewTopic && (
              <div className="panel" style={{ marginBottom: 0, backgroundColor: "var(--bg-elevated)" }}>
                <div className="field">
                  <label htmlFor="new_topic_name">New Topic Name</label>
                  <div className="actions-row">
                    <input
                      id="new_topic_name"
                      className="input"
                      style={{ flex: 1 }}
                      placeholder="e.g. Cloud & Container Security"
                      value={newTopicName}
                      onChange={(e) => setNewTopicName(e.target.value)}
                      maxLength={100}
                    />
                    <button
                      type="button"
                      className="btn btn-primary"
                      disabled={creatingTopic}
                      onClick={() => void handleCreateTopic()}
                    >
                      {creatingTopic ? "Adding..." : "Add Topic"}
                    </button>
                  </div>
                  {topicError && <span className="field-error">{topicError}</span>}
                </div>
              </div>
            )}

            {!isEdit && (
              <div className="field">
                <label htmlFor="replaces_question_public_id">
                  Replaces Leaked Question Ref (optional — for leak-response replacement)
                </label>
                <input
                  id="replaces_question_public_id"
                  className="input mono"
                  value={replacesQuestionPublicId}
                  onChange={(e) => setReplacesQuestionPublicId(e.target.value)}
                  placeholder="UUID reference of leaked question (leave blank normally)"
                />
              </div>
            )}

            <div className="field">
              <label htmlFor="question_text">Question Text (10–2000 characters)</label>
              <textarea
                id="question_text"
                className="textarea"
                rows={4}
                value={text}
                onChange={(e) => setText(e.target.value)}
                required
              />
              {fieldErrors.text && (
                <span className="field-error">{fieldErrors.text}</span>
              )}
            </div>

            <div className="form-row-2">
              <div className="field">
                <label htmlFor="option_a">Option A</label>
                <input
                  id="option_a"
                  className="input"
                  value={optionA}
                  onChange={(e) => setOptionA(e.target.value)}
                  required
                />
                {fieldErrors.option_a && (
                  <span className="field-error">{fieldErrors.option_a}</span>
                )}
              </div>

              <div className="field">
                <label htmlFor="option_b">Option B</label>
                <input
                  id="option_b"
                  className="input"
                  value={optionB}
                  onChange={(e) => setOptionB(e.target.value)}
                  required
                />
                {fieldErrors.option_b && (
                  <span className="field-error">{fieldErrors.option_b}</span>
                )}
              </div>

              <div className="field">
                <label htmlFor="option_c">Option C</label>
                <input
                  id="option_c"
                  className="input"
                  value={optionC}
                  onChange={(e) => setOptionC(e.target.value)}
                  required
                />
                {fieldErrors.option_c && (
                  <span className="field-error">{fieldErrors.option_c}</span>
                )}
              </div>

              <div className="field">
                <label htmlFor="option_d">Option D</label>
                <input
                  id="option_d"
                  className="input"
                  value={optionD}
                  onChange={(e) => setOptionD(e.target.value)}
                  required
                />
                {fieldErrors.option_d && (
                  <span className="field-error">{fieldErrors.option_d}</span>
                )}
              </div>
            </div>

            <div className="field" style={{ maxWidth: 240 }}>
              <label htmlFor="correct_option">Correct Option</label>
              <select
                id="correct_option"
                className="select"
                value={correctOption}
                onChange={(e) => setCorrectOption(e.target.value as CorrectOption)}
              >
                <option value="A">Option A</option>
                <option value="B">Option B</option>
                <option value="C">Option C</option>
                <option value="D">Option D</option>
              </select>
              {fieldErrors.correct_option && (
                <span className="field-error">{fieldErrors.correct_option}</span>
              )}
            </div>

            <div className="actions-row">
              <button
                type="submit"
                className="btn btn-primary"
                disabled={submitting}
              >
                {submitting
                  ? "Saving..."
                  : isEdit
                    ? "Save & Resubmit"
                    : "Submit Question"}
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
