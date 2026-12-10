import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import {
  ApiError,
  fetchAdminTopics,
  fetchCompromisedOverview,
  fetchCompromisedQuestions,
} from "../api/client";
import type {
  CompromisedOverview,
  CompromisedQuestionSummary,
  QuestionSecurityStatus,
  TopicAdmin,
} from "../api/types";

const SEC_STATUS_OPTIONS: QuestionSecurityStatus[] = [
  "SUSPECTED",
  "QUARANTINED",
  "PERMANENTLY_BLOCKED",
  "REPLACED",
  "ACTIVE",
];

function secBadgeClass(st: QuestionSecurityStatus): string {
  if (st === "PERMANENTLY_BLOCKED" || st === "QUARANTINED") return "badge-rejected";
  if (st === "SUSPECTED") return "badge-pending";
  return "badge-approved";
}

export function CompromisedQuestionsPage() {
  const [overview, setOverview] = useState<CompromisedOverview | null>(null);
  const [items, setItems] = useState<CompromisedQuestionSummary[]>([]);
  const [topics, setTopics] = useState<TopicAdmin[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [secFilter, setSecFilter] = useState("");
  const [topicFilter, setTopicFilter] = useState("");
  const [setterFilter, setSetterFilter] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [paperFilter, setPaperFilter] = useState("");

  async function loadAll() {
    setLoading(true);
    setError(null);
    try {
      const [ov, list, topicList] = await Promise.all([
        fetchCompromisedOverview(),
        fetchCompromisedQuestions({
          security_status: secFilter || undefined,
          topic_id: topicFilter ? Number(topicFilter) : undefined,
          setter: setterFilter || undefined,
          date_from: dateFrom || undefined,
          paper_public_id: paperFilter || undefined,
        }),
        fetchAdminTopics().catch(() => []),
      ]);
      setOverview(ov);
      setItems(list);
      setTopics(topicList);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load compromised questions");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void loadAll();
  }, [secFilter, topicFilter]);

  const handleFilter = (e: FormEvent) => {
    e.preventDefault();
    void loadAll();
  };

  return (
    <div>
      <header className="page-header">
        <div>
          <h2 className="page-title">Compromised Questions &amp; Quarantine</h2>
          <p className="page-subtitle">
            Quarantine prevents future paper generation and unreleased centre use only. It cannot recall or erase
            copies that were already downloaded, photographed, or shared externally.
          </p>
        </div>
      </header>

      {error && <div className="alert alert-error">{error}</div>}

      {overview && (
        <section className="metric-grid" aria-label="Compromised Question Metrics">
          <div className="metric-card">
            <div className="metric-label">Suspected</div>
            <div className="metric-value">{overview.suspected_count}</div>
          </div>
          <div className="metric-card">
            <div className="metric-label">Quarantined</div>
            <div className="metric-value">{overview.quarantined_count}</div>
          </div>
          <div className="metric-card">
            <div className="metric-label">Permanently Blocked</div>
            <div className="metric-value">{overview.permanently_blocked_count}</div>
          </div>
          <div className="metric-card">
            <div className="metric-label">Replaced</div>
            <div className="metric-value">{overview.replaced_count}</div>
          </div>
          <div className="metric-card">
            <div className="metric-label">Pending Replacements</div>
            <div className="metric-value">{overview.pending_replacements_count}</div>
          </div>
          <div className="metric-card">
            <div className="metric-label">Affected Papers</div>
            <div className="metric-value">{overview.affected_papers_count}</div>
          </div>
        </section>
      )}

      <div className="panel">
        <div className="panel-header">
          <h3 className="panel-title">Restricted &amp; Compromised Question Registry ({items.length})</h3>
          <form onSubmit={handleFilter} style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
            <select
              value={secFilter}
              onChange={(e) => setSecFilter(e.target.value)}
              aria-label="Filter security status"
            >
              <option value="">All Restricted States</option>
              {SEC_STATUS_OPTIONS.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
            <select
              value={topicFilter}
              onChange={(e) => setTopicFilter(e.target.value)}
              aria-label="Filter topic"
            >
              <option value="">All Topics</option>
              {topics.map((t) => (
                <option key={t.id} value={String(t.id)}>
                  {t.name}
                </option>
              ))}
            </select>
            <input
              value={setterFilter}
              onChange={(e) => setSetterFilter(e.target.value)}
              placeholder="Setter username"
              aria-label="Filter setter"
            />
            <input
              type="date"
              value={dateFrom}
              onChange={(e) => setDateFrom(e.target.value)}
              aria-label="Filter date from"
            />
            <input
              value={paperFilter}
              onChange={(e) => setPaperFilter(e.target.value)}
              placeholder="Paper Ref"
              aria-label="Filter paper ref"
            />
            <button type="submit" className="btn-secondary">
              Filter
            </button>
          </form>
        </div>

        {loading ? (
          <p className="page-subtitle">Loading compromised question registry...</p>
        ) : items.length === 0 ? (
          <p className="page-subtitle">No compromised or flagged questions match the current filters.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Question Ref</th>
                  <th>Topic</th>
                  <th>Setter</th>
                  <th>Version</th>
                  <th>Investigation</th>
                  <th>Security Status</th>
                  <th>Quarantined / Blocked</th>
                  <th>Approving Admin</th>
                  <th>Replacement</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => (
                  <tr key={item.question_public_id}>
                    <td className="mono">{item.question_public_id}</td>
                    <td>{item.topic_name}</td>
                    <td>{item.setter_username}</td>
                    <td>
                      {item.latest_version_number !== null
                        ? `v${item.latest_version_number}`
                        : item.version_fingerprint_status}
                    </td>
                    <td>
                      {item.investigation_public_id ? (
                        <Link to={`/admin/investigations/${item.investigation_public_id}`}>
                          {item.investigation_reference}
                        </Link>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td>
                      <span className={`badge ${secBadgeClass(item.security_status)}`}>
                        {item.security_status}
                      </span>
                      {item.duplicate_flag_status === "FLAGGED" && (
                        <div>
                          <small className="badge badge-rejected">DUPLICATE FLAGGED</small>
                        </div>
                      )}
                    </td>
                    <td>
                      {item.quarantined_at ? new Date(item.quarantined_at).toLocaleString() : "—"}
                    </td>
                    <td>{item.approving_admin_username ?? item.permanently_blocked_by_username ?? "—"}</td>
                    <td>
                      {item.replacement_status} ({item.affected_papers_count} paper
                      {item.affected_papers_count === 1 ? "" : "s"})
                    </td>
                    <td>
                      <Link
                        to={`/admin/compromised-questions/${item.question_public_id}`}
                        className="btn-secondary"
                      >
                        Inspect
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
