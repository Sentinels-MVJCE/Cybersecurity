import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import {
  ApiError,
  createQuestion,
  fetchQuestion,
  fetchTopics,
  updateQuestion,
} from "../api/client";
import type { CorrectOption, Difficulty, Topic } from "../api/types";

export function QuestionSubmissionPage() {
  const { questionId } = useParams<{ questionId: string }>();
  const isEdit = Boolean(questionId);
  const navigate = useNavigate();

  const [topics, setTopics] = useState<Topic[]>([]);
  const [topicId, setTopicId] = useState<string>("");
  const [difficulty, setDifficulty] = useState<Difficulty>("MEDIUM");
  const [text, setText] = useState("");
  const [optionA, setOptionA] = useState("");
  const [optionB, setOptionB] = useState("");
  const [optionC, setOptionC] = useState("");
  const [optionD, setOptionD] = useState("");
  const [correctOption, setCorrectOption] = useState<CorrectOption>("A");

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
        if (topicList.length > 0 && !isEdit) {
          setTopicId(String(topicList[0].id));
        }

        if (isEdit && questionId) {
          const q = await fetchQuestion(Number(questionId));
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
  }, [isEdit, questionId]);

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
    };

    try {
      if (isEdit && questionId) {
        await updateQuestion(Number(questionId), payload);
        setSuccess("Question updated and returned to PENDING review.");
        setTimeout(() => navigate("/setter"), 400);
      } else {
        const created = await createQuestion(payload);
        setSuccess(`Question #${created.id} submitted with status PENDING.`);
        setText("");
        setOptionA("");
        setOptionB("");
        setOptionC("");
        setOptionD("");
        setCorrectOption("A");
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
            {isEdit ? `Edit Question #${questionId}` : "Submit Question"}
          </h2>
          <p className="page-subtitle">
            {isEdit
              ? "Revising a PENDING or REJECTED question returns it to PENDING status."
              : "All new submissions enter PENDING review and are checked for duplicate content."}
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

      <div className="panel">
        {loading ? (
          <p>Loading question form...</p>
        ) : (
          <form className="form-grid" onSubmit={(e) => void handleSubmit(e)}>
            <div className="form-row-2">
              <div className="field">
                <label htmlFor="topic_id">Topic</label>
                <select
                  id="topic_id"
                  className="select"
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
