import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  ApiError,
  adminCreateTopic,
  adminUpdateTopic,
  confirmAdminTotpEnrollment,
  createSetterAccount,
  fetchAdminSetters,
  fetchAdminTopics,
  fetchAdminTotpStatus,
  fetchLeakSetterScope,
  fetchPaperQuestionCap,
  startAdminTotpEnrollment,
  updateLeakSetterScope,
  updatePaperQuestionCap,
  updateSetterStatus,
} from "../api/client";
import type {
  LeakSetterScopeValue,
  SetterSummary,
  StepupIssueResponse,
  TopicAdmin,
  TotpEnrollStart,
  TotpStatus,
} from "../api/types";
import { AdminStepupModal, EditTokenCountdown } from "../components/AdminStepupModal";

export function AdminManagePage() {
  const [setters, setSetters] = useState<SetterSummary[]>([]);
  const [topics, setTopics] = useState<TopicAdmin[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [newSetterUsername, setNewSetterUsername] = useState("");
  const [newSetterPassword, setNewSetterPassword] = useState("");
  const [newTopicName, setNewTopicName] = useState("");
  const [renameTopicId, setRenameTopicId] = useState<number | null>(null);
  const [renameValue, setRenameValue] = useState("");
  const [totpStatus, setTotpStatus] = useState<TotpStatus | null>(null);
  const [totpEnroll, setTotpEnroll] = useState<TotpEnrollStart | null>(null);
  const [totpConfirmCode, setTotpConfirmCode] = useState("");
  const [recoveryCodes, setRecoveryCodes] = useState<string[] | null>(null);
  const [paperCap, setPaperCap] = useState<number>(90);
  const [capInput, setCapInput] = useState<string>("90");
  const [capStepupOpen, setCapStepupOpen] = useState(false);
  const [capToken, setCapToken] = useState<StepupIssueResponse | null>(null);
  const [leakScope, setLeakScope] = useState<LeakSetterScopeValue>("SETTER_IN_AFFECTED_PAPERS");

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [setterList, topicList, tStatus, capInfo, scopeInfo] = await Promise.all([
        fetchAdminSetters(),
        fetchAdminTopics(),
        fetchAdminTotpStatus().catch(() => null),
        fetchPaperQuestionCap().catch(() => null),
        fetchLeakSetterScope().catch(() => null),
      ]);
      setSetters(setterList);
      setTopics(topicList);
      setTotpStatus(tStatus);
      if (capInfo) {
        setPaperCap(capInfo.paper_question_cap);
        setCapInput(String(capInfo.paper_question_cap));
      }
      if (scopeInfo) {
        setLeakScope(scopeInfo.leak_setter_scope);
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load management data");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleCreateSetter = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setNotice(null);
    try {
      const created = await createSetterAccount(newSetterUsername.trim(), newSetterPassword);
      setNewSetterUsername("");
      setNewSetterPassword("");
      setNotice(`Setter account "${created.username}" created.`);
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to create setter");
    }
  };

  const handleSaveLeakScope = async () => {
    setError(null);
    setNotice(null);
    try {
      const updated = await updateLeakSetterScope(
        leakScope,
        "Updated via Admin Security Configuration panel"
      );
      setLeakScope(updated.leak_setter_scope);
      setNotice(`LEAK_SETTER_SCOPE updated to ${updated.leak_setter_scope}.`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update LEAK_SETTER_SCOPE");
    }
  };

  const handleToggleSetter = async (setter: SetterSummary) => {
    setError(null);
    setNotice(null);
    try {
      const updated = await updateSetterStatus(setter.username, !setter.is_active);
      setNotice(
        `Setter "${updated.username}" ${updated.is_active ? "activated" : "deactivated"}.`
      );
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update setter status");
    }
  };

  const handleCreateTopic = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setNotice(null);
    try {
      const created = await adminCreateTopic(newTopicName);
      setNewTopicName("");
      setNotice(`Topic "${created.name}" created.`);
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to create topic");
    }
  };

  const handleToggleTopic = async (topic: TopicAdmin) => {
    setError(null);
    setNotice(null);
    try {
      const updated = await adminUpdateTopic(topic.id, { is_active: !topic.is_active });
      setNotice(
        `Topic "${updated.name}" ${updated.is_active ? "activated" : "deactivated"}.`
      );
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update topic");
    }
  };

  const handleRenameTopic = async (topicId: number) => {
    setError(null);
    setNotice(null);
    try {
      const updated = await adminUpdateTopic(topicId, { name: renameValue });
      setRenameTopicId(null);
      setRenameValue("");
      setNotice(`Topic renamed to "${updated.name}".`);
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to rename topic");
    }
  };

  const handleStartTotpEnroll = async () => {
    setError(null);
    setNotice(null);
    setRecoveryCodes(null);
    try {
      const started = await startAdminTotpEnrollment();
      setTotpEnroll(started);
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to start TOTP enrollment");
    }
  };

  const handleConfirmTotpEnroll = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setNotice(null);
    try {
      const confirmed = await confirmAdminTotpEnrollment(totpConfirmCode.trim());
      setTotpEnroll(null);
      setTotpConfirmCode("");
      setRecoveryCodes(confirmed.recovery_codes);
      setNotice("Admin TOTP enrolled. Save the 8 one-time recovery codes now.");
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Invalid TOTP verification code");
    }
  };

  const submitCapUpdate = async (tokenStr: string) => {
    setError(null);
    setNotice(null);
    const parsed = Number(capInput);
    try {
      const updated = await updatePaperQuestionCap(parsed, tokenStr);
      setPaperCap(updated.paper_question_cap);
      setNotice(`Per-paper question cap updated to ${updated.paper_question_cap}.`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update paper cap");
    }
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <h2 className="page-title">Setters & Examination Topics</h2>
          <p className="page-subtitle">
            Provision and manage setter accounts and examination topics. Existing questions retain their topic links.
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

      <div className="panel security-zone">
        <div className="panel-header">
          <div>
            <h3 className="panel-title">Admin Second Factor (TOTP) & Paper Cap Controls</h3>
            <p className="page-subtitle">
              RFC 6238 TOTP (SHA-1, 6 digits, 30s) is required before editing paper questions or approving leak-lock unlocks.
            </p>
          </div>
          {capToken && (
            <EditTokenCountdown
              expiresAt={capToken.expires_at}
              onExpired={() => setCapToken(null)}
            />
          )}
        </div>

        <div className="actions-row" style={{ gap: "1rem", flexWrap: "wrap", marginBottom: "0.75rem" }}>
          <span>
            <strong>TOTP Status:</strong>{" "}
            <span className={totpStatus?.enrolled ? "badge badge-approved" : "badge badge-pending"}>
              {totpStatus?.enrolled
                ? `ENROLLED (${totpStatus.unused_recovery_codes_count} recovery codes unused)`
                : totpStatus?.pending_confirmation
                ? "PENDING CONFIRMATION"
                : "NOT ENROLLED"}
            </span>
          </span>
          {!totpStatus?.enrolled && (
            <button type="button" className="btn btn-primary btn-sm" onClick={() => void handleStartTotpEnroll()}>
              Enroll TOTP Authenticator
            </button>
          )}
        </div>

        {totpEnroll && (
          <div className="card" style={{ marginBottom: "0.75rem" }}>
            <p>
              <strong>One-Time Authenticator URI (shown once — never stored in plaintext):</strong>
            </p>
            <div className="code-block" style={{ marginBottom: "0.5rem" }}>
              {totpEnroll.otpauth_uri}
            </div>
            <form className="actions-row" onSubmit={(e) => void handleConfirmTotpEnroll(e)}>
              <input
                type="text"
                inputMode="numeric"
                className="input mono"
                placeholder="Enter 6-digit code to confirm"
                aria-label="Confirm TOTP Code"
                value={totpConfirmCode}
                onChange={(e) => setTotpConfirmCode(e.target.value)}
                required
                style={{ maxWidth: 260 }}
              />
              <button type="submit" className="btn btn-primary btn-sm">
                Confirm Enrollment
              </button>
            </form>
          </div>
        )}

        {recoveryCodes && (
          <div className="alert alert-info" role="status" style={{ marginBottom: "0.75rem" }}>
            <strong>One-Time Recovery Codes (shown once — stored as Argon2id hashes):</strong>
            <div className="code-block" style={{ marginTop: "0.4rem" }}>
              {recoveryCodes.join("   ")}
            </div>
          </div>
        )}

        <AdminStepupModal
          open={capStepupOpen}
          title="Step-Up Required to Update PAPER_QUESTION_CAP"
          scopeType="PAPER_CAP"
          onClose={() => setCapStepupOpen(false)}
          onSuccess={(issued) => {
            setCapToken(issued);
            setCapStepupOpen(false);
            void submitCapUpdate(issued.edit_token);
          }}
        />

        <div className="actions-row" style={{ gap: "0.5rem", flexWrap: "wrap" }}>
          <label htmlFor="paper_cap_input">
            <strong>Per-Paper Question Cap (current: {paperCap}):</strong>
          </label>
          <input
            id="paper_cap_input"
            type="number"
            min={1}
            max={500}
            className="input mono"
            value={capInput}
            onChange={(e) => setCapInput(e.target.value)}
            style={{ maxWidth: 110 }}
          />
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => {
              if (capToken && new Date(capToken.expires_at).getTime() > Date.now()) {
                void submitCapUpdate(capToken.edit_token);
              } else {
                setCapStepupOpen(true);
              }
            }}
          >
            Raise / Update Cap (Step-Up)
          </button>
        </div>

        <div className="actions-row" style={{ gap: "0.5rem", flexWrap: "wrap", marginTop: "0.75rem" }}>
          <label htmlFor="leak_setter_scope_select">
            <strong>Leak-Lock Setter Scope:</strong>
          </label>
          <select
            id="leak_setter_scope_select"
            className="select"
            value={leakScope}
            onChange={(e) => setLeakScope(e.target.value as LeakSetterScopeValue)}
          >
            <option value="SETTER_IN_AFFECTED_PAPERS">
              SETTER_IN_AFFECTED_PAPERS (default — lock setter questions in affected papers &amp; propagate to papers using them)
            </option>
            <option value="PAPER_ONLY">
              PAPER_ONLY (lock only papers containing reported question)
            </option>
            <option value="SETTER_ALL_QUESTIONS">
              SETTER_ALL_QUESTIONS (lock all questions by setter across bank &amp; affected papers)
            </option>
          </select>
          <button
            type="button"
            className="btn btn-sm btn-primary"
            onClick={() => void handleSaveLeakScope()}
          >
            Save Scope
          </button>
        </div>
      </div>

      <div className="panel">
        <div className="panel-header">
          <h3 className="panel-title">Setter Accounts</h3>
        </div>
        <form className="filter-bar" onSubmit={(e) => void handleCreateSetter(e)}>
          <div className="field">
            <label htmlFor="setter_username">Username</label>
            <input
              id="setter_username"
              className="input"
              value={newSetterUsername}
              onChange={(e) => setNewSetterUsername(e.target.value)}
              placeholder="e.g. setter3"
              required
            />
          </div>
          <div className="field">
            <label htmlFor="setter_password">Initial Password (min 8 chars)</label>
            <input
              id="setter_password"
              type="password"
              className="input"
              value={newSetterPassword}
              onChange={(e) => setNewSetterPassword(e.target.value)}
              minLength={8}
              required
            />
          </div>
          <button type="submit" className="btn btn-primary">
            Create Setter
          </button>
        </form>

        {loading ? (
          <p>Loading setter accounts...</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Username</th>
                  <th>Status</th>
                  <th>Created</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {setters.map((s) => (
                  <tr key={s.username}>
                    <td>{s.username}</td>
                    <td>
                      <span className={s.is_active ? "badge badge-approved" : "badge badge-rejected"}>
                        {s.is_active ? "ACTIVE" : "DEACTIVATED"}
                      </span>
                    </td>
                    <td>{new Date(s.created_at).toLocaleDateString()}</td>
                    <td>
                      <button
                        type="button"
                        className={s.is_active ? "btn btn-sm btn-danger" : "btn btn-sm btn-success"}
                        onClick={() => void handleToggleSetter(s)}
                      >
                        {s.is_active ? "Deactivate" : "Activate"}
                      </button>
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
          <h3 className="panel-title">Examination Topics</h3>
        </div>
        <form className="filter-bar" onSubmit={(e) => void handleCreateTopic(e)}>
          <div className="field" style={{ minWidth: 280 }}>
            <label htmlFor="admin_topic_name">New Topic Name</label>
            <input
              id="admin_topic_name"
              className="input"
              value={newTopicName}
              onChange={(e) => setNewTopicName(e.target.value)}
              placeholder="e.g. Web Application Security"
              required
            />
          </div>
          <button type="submit" className="btn btn-primary">
            Add Topic
          </button>
        </form>

        {loading ? (
          <p>Loading topics...</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Topic Name</th>
                  <th>Questions</th>
                  <th>Created By</th>
                  <th>Status</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {topics.map((t) => (
                  <tr key={t.id}>
                    <td>
                      {renameTopicId === t.id ? (
                        <div className="actions-row">
                          <input
                            className="input"
                            value={renameValue}
                            onChange={(e) => setRenameValue(e.target.value)}
                          />
                          <button
                            type="button"
                            className="btn btn-sm btn-primary"
                            onClick={() => void handleRenameTopic(t.id)}
                          >
                            Save
                          </button>
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() => setRenameTopicId(null)}
                          >
                            Cancel
                          </button>
                        </div>
                      ) : (
                        t.name
                      )}
                    </td>
                    <td className="mono">{t.question_count}</td>
                    <td>{t.created_by_username ?? "System"}</td>
                    <td>
                      <span className={t.is_active ? "badge badge-approved" : "badge badge-rejected"}>
                        {t.is_active ? "ACTIVE" : "INACTIVE"}
                      </span>
                    </td>
                    <td>
                      <div className="actions-row">
                        <button
                          type="button"
                          className="btn btn-sm"
                          onClick={() => {
                            setRenameTopicId(t.id);
                            setRenameValue(t.name);
                          }}
                        >
                          Rename
                        </button>
                        <button
                          type="button"
                          className={t.is_active ? "btn btn-sm btn-danger" : "btn btn-sm btn-success"}
                          onClick={() => void handleToggleTopic(t)}
                        >
                          {t.is_active ? "Deactivate" : "Activate"}
                        </button>
                      </div>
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
