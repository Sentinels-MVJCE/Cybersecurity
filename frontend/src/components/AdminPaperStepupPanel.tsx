import { useEffect, useState, type FormEvent } from "react";
import {
  ApiError,
  adminInsertPaperQuestion,
  fetchTopics,
} from "../api/client";
import type {
  CorrectOption,
  Difficulty,
  StepupIssueResponse,
  Topic,
} from "../api/types";
import { AdminStepupModal, EditTokenCountdown } from "./AdminStepupModal";

export function AdminPaperStepupPanel({
  paperRef,
  activeToken,
  onTokenChange,
  onChanged,
  onError,
}: {
  paperRef: string;
  activeToken: StepupIssueResponse | null;
  onTokenChange: (token: StepupIssueResponse | null) => void;
  onChanged: () => Promise<void>;
  onError: (msg: string | null) => void;
}) {
  const [modalOpen, setModalOpen] = useState(false);
  const [insertOpen, setInsertOpen] = useState(false);
  const [topics, setTopics] = useState<Topic[]>([]);
  const [topicId, setTopicId] = useState<number>(1);
  const [difficulty, setDifficulty] = useState<Difficulty>("MEDIUM");
  const [text, setText] = useState("");
  const [optA, setOptA] = useState("");
  const [optB, setOptB] = useState("");
  const [optC, setOptC] = useState("");
  const [optD, setOptD] = useState("");
  const [correct, setCorrect] = useState<CorrectOption>("A");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    void fetchTopics()
      .then((list) => {
        setTopics(list);
        if (list.length > 0) setTopicId(list[0].id);
      })
      .catch(() => {});
  }, []);

  const handleInsert = async (e: FormEvent) => {
    e.preventDefault();
    if (!activeToken) {
      setModalOpen(true);
      return;
    }
    setBusy(true);
    onError(null);
    setNotice(null);
    try {
      await adminInsertPaperQuestion(
        paperRef,
        {
          topic_id: topicId,
          difficulty,
          text: text.trim(),
          option_a: optA.trim(),
          option_b: optB.trim(),
          option_c: optC.trim(),
          option_d: optD.trim(),
          correct_option: correct,
        },
        activeToken.edit_token
      );
      setText("");
      setOptA("");
      setOptB("");
      setOptC("");
      setOptD("");
      setInsertOpen(false);
      setNotice("Question inserted via ADMIN_STEPUP and attributed cleanly.");
      await onChanged();
    } catch (err) {
      onError(err instanceof ApiError ? err.message : "Failed to insert question into paper");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div style={{ marginBottom: "1rem" }}>
      <div className="actions-row" style={{ gap: "0.75rem", flexWrap: "wrap", marginBottom: "0.5rem" }}>
        {activeToken ? (
          <>
            <EditTokenCountdown
              expiresAt={activeToken.expires_at}
              onExpired={() => onTokenChange(null)}
            />
            <button
              type="button"
              className="btn btn-primary btn-sm"
              onClick={() => setInsertOpen((v) => !v)}
            >
              {insertOpen ? "Close Insert Form" : "+ Insert Question (Step-Up)"}
            </button>
          </>
        ) : (
          <button
            type="button"
            className="btn btn-primary btn-sm"
            onClick={() => setModalOpen(true)}
          >
            Unlock Paper Editing (Step-Up TOTP)
          </button>
        )}
      </div>

      {notice && (
        <div className="alert alert-success" role="status">
          {notice}
        </div>
      )}

      <AdminStepupModal
        open={modalOpen}
        title="Admin Paper-Edit Step-Up Verification"
        paperRef={paperRef}
        onClose={() => setModalOpen(false)}
        onSuccess={(issued) => {
          onTokenChange(issued);
          setModalOpen(false);
        }}
      />

      {insertOpen && activeToken && (
        <div className="panel security-zone">
          <h3 className="panel-title">Insert Question into Paper (ADMIN_STEPUP)</h3>
          <form className="form-grid" onSubmit={(e) => void handleInsert(e)}>
            <div className="filter-bar">
              <div className="field">
                <label htmlFor="admin-ins-topic">Topic</label>
                <select
                  id="admin-ins-topic"
                  className="input"
                  value={topicId}
                  onChange={(e) => setTopicId(Number(e.target.value))}
                >
                  {topics.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.name}
                    </option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label htmlFor="admin-ins-diff">Difficulty</label>
                <select
                  id="admin-ins-diff"
                  className="input"
                  value={difficulty}
                  onChange={(e) => setDifficulty(e.target.value as Difficulty)}
                >
                  <option value="EASY">EASY</option>
                  <option value="MEDIUM">MEDIUM</option>
                  <option value="HARD">HARD</option>
                </select>
              </div>
              <div className="field">
                <label htmlFor="admin-ins-correct">Correct Option</label>
                <select
                  id="admin-ins-correct"
                  className="input"
                  value={correct}
                  onChange={(e) => setCorrect(e.target.value as CorrectOption)}
                >
                  <option value="A">A</option>
                  <option value="B">B</option>
                  <option value="C">C</option>
                  <option value="D">D</option>
                </select>
              </div>
            </div>

            <div className="field">
              <label htmlFor="admin-ins-text">Question Text</label>
              <textarea
                id="admin-ins-text"
                className="input"
                rows={2}
                required
                minLength={10}
                value={text}
                onChange={(e) => setText(e.target.value)}
              />
            </div>
            <div className="filter-bar">
              <input
                aria-label="Option A"
                className="input"
                placeholder="Option A"
                required
                value={optA}
                onChange={(e) => setOptA(e.target.value)}
              />
              <input
                aria-label="Option B"
                className="input"
                placeholder="Option B"
                required
                value={optB}
                onChange={(e) => setOptB(e.target.value)}
              />
              <input
                aria-label="Option C"
                className="input"
                placeholder="Option C"
                required
                value={optC}
                onChange={(e) => setOptC(e.target.value)}
              />
              <input
                aria-label="Option D"
                className="input"
                placeholder="Option D"
                required
                value={optD}
                onChange={(e) => setOptD(e.target.value)}
              />
            </div>
            <div>
              <button type="submit" className="btn btn-primary btn-sm" disabled={busy}>
                {busy ? "Inserting..." : "Insert Question"}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
