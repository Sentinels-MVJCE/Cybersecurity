import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  ApiError,
  adminCreateTopic,
  adminUpdateTopic,
  createSetterAccount,
  fetchAdminSetters,
  fetchAdminTopics,
  updateSetterStatus,
} from "../api/client";
import type { SetterSummary, TopicAdmin } from "../api/types";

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

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [setterList, topicList] = await Promise.all([
        fetchAdminSetters(),
        fetchAdminTopics(),
      ]);
      setSetters(setterList);
      setTopics(topicList);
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
