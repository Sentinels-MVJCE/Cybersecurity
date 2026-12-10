import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import {
  ApiError,
  detectQuestionLeak,
  fetchAdminSecurityAlerts,
  fetchInvestigationCases,
  fetchInvestigationOverview,
} from "../api/client";
import type {
  AdminSecurityAlert,
  DetectLeakResponse,
  InvestigationStatus,
  LeakInvestigationOverview,
  LeakInvestigationSummary,
} from "../api/types";

const STATUS_OPTIONS: InvestigationStatus[] = [
  "NEW",
  "NEEDS_INVESTIGATION",
  "UNDER_INVESTIGATION",
  "SUSPECTED_SOURCE_IDENTIFIED",
  "INSUFFICIENT_EVIDENCE",
  "FALSE_ALARM",
  "RESOLVED",
];

function statusBadgeClass(status: string): string {
  if (status === "FALSE_ALARM" || status === "RESOLVED") return "badge-approved";
  if (status === "SUSPECTED_SOURCE_IDENTIFIED" || status === "NEEDS_INVESTIGATION") {
    return "badge-rejected";
  }
  return "badge-pending";
}

export function LeakInvestigationsPage() {
  const [overview, setOverview] = useState<LeakInvestigationOverview | null>(null);
  const [cases, setCases] = useState<LeakInvestigationSummary[]>([]);
  const [alerts, setAlerts] = useState<AdminSecurityAlert[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Filter state
  const [statusFilter, setStatusFilter] = useState("");
  const [questionFilter, setQuestionFilter] = useState("");
  const [paperFilter, setPaperFilter] = useState("");
  const [reporterFilter, setReporterFilter] = useState("");
  const [methodFilter, setMethodFilter] = useState("");

  // Detection submission state
  const [suspectedText, setSuspectedText] = useState("");
  const [opt1, setOpt1] = useState("");
  const [opt2, setOpt2] = useState("");
  const [opt3, setOpt3] = useState("");
  const [opt4, setOpt4] = useState("");
  const [questionPos, setQuestionPos] = useState("");
  const [threshold, setThreshold] = useState("0.65");
  const [openCase, setOpenCase] = useState(true);
  const [detecting, setDetecting] = useState(false);
  const [detectError, setDetectError] = useState<string | null>(null);
  const [detectResult, setDetectResult] = useState<DetectLeakResponse | null>(null);

  async function loadAll() {
    setLoading(true);
    setError(null);
    try {
      const [ov, list, secAlerts] = await Promise.all([
        fetchInvestigationOverview(),
        fetchInvestigationCases({
          status: statusFilter || undefined,
          question_public_id: questionFilter || undefined,
          paper_public_id: paperFilter || undefined,
          reporter: reporterFilter || undefined,
          method: methodFilter || undefined,
        }),
        fetchAdminSecurityAlerts().catch(() => []),
      ]);
      setOverview(ov);
      setCases(list);
      setAlerts(secAlerts.filter((a) => a.event_type.startsWith("INVESTIGATION_")));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load leak investigations");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void loadAll();
  }, [statusFilter, methodFilter]);

  const handleFilterSubmit = (e: FormEvent) => {
    e.preventDefault();
    void loadAll();
  };

  const handleDetectSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setDetecting(true);
    setDetectError(null);
    try {
      const opts = [opt1, opt2, opt3, opt4].map((o) => o.trim()).filter(Boolean);
      const parsedPos = questionPos.trim() ? Number(questionPos.trim()) : undefined;
      const parsedThresh = threshold.trim() ? Number(threshold.trim()) : undefined;
      const res = await detectQuestionLeak({
        suspected_text: suspectedText,
        suspected_options: opts,
        ...(parsedPos && Number.isFinite(parsedPos) ? { question_position: parsedPos } : {}),
        ...(parsedThresh && Number.isFinite(parsedThresh) ? { threshold: parsedThresh } : {}),
        open_case_if_missing: openCase,
      });
      setDetectResult(res);
      await loadAll();
    } catch (err) {
      setDetectError(err instanceof ApiError ? err.message : "Detection run failed");
    } finally {
      setDetecting(false);
    }
  };

  return (
    <div>
      <header className="page-header">
        <div>
          <h2 className="page-title">Leak Detection &amp; Investigation</h2>
          <p className="page-subtitle">
            Suspected, not proven — trace matched question provenance, candidate permutation indicators (4! = 24),
            and encrypted evidence without touching custodian keys or unlocking locked papers.
          </p>
        </div>
      </header>

      {error && <div className="alert alert-error">{error}</div>}

      {overview && (
        <section className="metric-grid" aria-label="Investigation Overview Metrics">
          <div className="metric-card">
            <div className="metric-label">Total Incidents</div>
            <div className="metric-value">{overview.total}</div>
          </div>
          <div className="metric-card">
            <div className="metric-label">Needs Investigation / New</div>
            <div className="metric-value">
              {overview.new_count + overview.needs_investigation_count}
            </div>
          </div>
          <div className="metric-card">
            <div className="metric-label">Under Investigation</div>
            <div className="metric-value">{overview.under_investigation_count}</div>
          </div>
          <div className="metric-card">
            <div className="metric-label">Suspected Source / Insufficient</div>
            <div className="metric-value">
              {overview.suspected_source_identified_count} / {overview.insufficient_evidence_count}
            </div>
          </div>
          <div className="metric-card">
            <div className="metric-label">False Alarms / Resolved</div>
            <div className="metric-value">
              {overview.false_alarms_count} / {overview.resolved_count}
            </div>
          </div>
          <div className="metric-card">
            <div className="metric-label">Affected Papers / Questions</div>
            <div className="metric-value">
              {overview.affected_papers_count} / {overview.affected_questions_count}
            </div>
          </div>
        </section>
      )}

      {alerts.length > 0 && (
        <div className="panel security-zone" role="region" aria-label="Investigation Alerts">
          <div className="panel-header">
            <h3 className="panel-title">Recent Investigation Alerts ({alerts.length})</h3>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Event</th>
                  <th>Reason</th>
                  <th>Case</th>
                  <th>Time</th>
                </tr>
              </thead>
              <tbody>
                {alerts.slice(0, 6).map((al, i) => (
                  <tr key={`${al.event_type}-${al.created_at}-${i}`}>
                    <td>
                      <span className="badge badge-pending">{al.event_type}</span>
                    </td>
                    <td className="mono">{al.reason_code}</td>
                    <td>
                      {al.case_public_id ? (
                        <Link to={`/admin/investigations/${al.case_public_id}`}>Open Incident</Link>
                      ) : (
                        <span className="mono">{al.target_ref}</span>
                      )}
                    </td>
                    <td>{new Date(al.created_at).toLocaleString()}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <div className="panel">
        <div className="panel-header">
          <div>
            <h3 className="panel-title">Submit Suspected Material for Leak Detection</h3>
            <p className="page-subtitle">
              Submitted text is stored strictly as encrypted evidence at rest (never logged in plaintext). Matches
              return potential sources and indicator scores only.
            </p>
          </div>
        </div>
        {detectError && <div className="alert alert-error">{detectError}</div>}
        <form onSubmit={handleDetectSubmit} className="form-grid">
          <label className="field-block" style={{ gridColumn: "1 / -1" }}>
            <span>Suspected Question Text *</span>
            <textarea
              required
              minLength={5}
              rows={3}
              value={suspectedText}
              onChange={(e) => setSuspectedText(e.target.value)}
              placeholder="Paste suspected leaked stem text..."
            />
          </label>
          <label className="field-block">
            <span>Observed Option 1 (optional)</span>
            <input value={opt1} onChange={(e) => setOpt1(e.target.value)} placeholder="Displayed option 1" />
          </label>
          <label className="field-block">
            <span>Observed Option 2 (optional)</span>
            <input value={opt2} onChange={(e) => setOpt2(e.target.value)} placeholder="Displayed option 2" />
          </label>
          <label className="field-block">
            <span>Observed Option 3 (optional)</span>
            <input value={opt3} onChange={(e) => setOpt3(e.target.value)} placeholder="Displayed option 3" />
          </label>
          <label className="field-block">
            <span>Observed Option 4 (optional)</span>
            <input value={opt4} onChange={(e) => setOpt4(e.target.value)} placeholder="Displayed option 4" />
          </label>
          <label className="field-block">
            <span>Observed Question Position (1-based)</span>
            <input
              type="number"
              min={1}
              max={500}
              value={questionPos}
              onChange={(e) => setQuestionPos(e.target.value)}
              placeholder="Optional"
            />
          </label>
          <label className="field-block">
            <span>Near-Match Threshold (0-1)</span>
            <input value={threshold} onChange={(e) => setThreshold(e.target.value)} />
          </label>
          <label className="field-block" style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
            <input type="checkbox" checked={openCase} onChange={(e) => setOpenCase(e.target.checked)} />
            <span>Open or record inside an investigation case</span>
          </label>
          <div style={{ display: "flex", alignItems: "flex-end" }}>
            <button type="submit" className="btn-primary" disabled={detecting}>
              {detecting ? "Analyzing..." : "Run Leak Detection"}
            </button>
          </div>
        </form>

        {detectResult && (
          <div className="security-zone" style={{ marginTop: "1rem", padding: "1rem" }}>
            <div className="panel-header">
              <div>
                <strong>
                  Detection Complete — Reference{" "}
                  <Link to={`/admin/investigations/${detectResult.case_public_id}`}>
                    {detectResult.case_reference}
                  </Link>
                </strong>
                <div className="page-subtitle">
                  {detectResult.disclaimer} (Legacy unfingerprinted versions:{" "}
                  {detectResult.unfingerprinted_legacy_count})
                </div>
              </div>
              <Link
                to={`/admin/investigations/${detectResult.case_public_id}`}
                className="btn-secondary"
              >
                Open Incident Detail
              </Link>
            </div>
            {detectResult.matches.length === 0 ? (
              <p className="page-subtitle">No questions met the similarity threshold ({detectResult.threshold_used}).</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Question Ref</th>
                      <th>Method</th>
                      <th>Score</th>
                      <th>Version Fingerprint</th>
                      <th>Variant Indicator (Suspected, not proven)</th>
                      <th>Papers</th>
                    </tr>
                  </thead>
                  <tbody>
                    {detectResult.matches.map((m) => (
                      <tr key={m.public_id}>
                        <td className="mono">{m.question_public_id}</td>
                        <td>{m.match_method}</td>
                        <td>{(m.similarity_score * 100).toFixed(1)}%</td>
                        <td>
                          {m.version_number !== null
                            ? `v${m.version_number}`
                            : m.version_fingerprint_status}
                        </td>
                        <td>
                          <span className="badge badge-pending">{m.indicator_label}</span>{" "}
                          <small>{m.disclaimer}</small>
                          {m.candidate_pool_count !== null && (
                            <div>
                              <small>
                                Matched {m.candidate_match_count ?? 0} of {m.candidate_pool_count} candidates
                                {m.weak_indicator_note ? ` — ${m.weak_indicator_note}` : ""}
                              </small>
                            </div>
                          )}
                        </td>
                        <td className="mono">
                          {m.paper_public_ids.length > 0 ? m.paper_public_ids.join(", ") : "None"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </div>

      <div className="panel">
        <div className="panel-header">
          <h3 className="panel-title">Investigation Cases ({cases.length})</h3>
          <form onSubmit={handleFilterSubmit} style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
            <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)} aria-label="Filter status">
              <option value="">All Statuses</option>
              {STATUS_OPTIONS.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
            <select value={methodFilter} onChange={(e) => setMethodFilter(e.target.value)} aria-label="Filter method">
              <option value="">All Methods</option>
              <option value="EXACT_HASH">EXACT_HASH</option>
              <option value="NEAR_CHAR">NEAR_CHAR</option>
              <option value="NEAR_TOKEN_SET">NEAR_TOKEN_SET</option>
              <option value="NEAR_OPTION">NEAR_OPTION</option>
              <option value="VARIANT_PERMUTATION">VARIANT_PERMUTATION</option>
            </select>
            <input
              value={questionFilter}
              onChange={(e) => setQuestionFilter(e.target.value)}
              placeholder="Question Ref"
              aria-label="Filter question ref"
            />
            <input
              value={paperFilter}
              onChange={(e) => setPaperFilter(e.target.value)}
              placeholder="Paper Ref"
              aria-label="Filter paper ref"
            />
            <input
              value={reporterFilter}
              onChange={(e) => setReporterFilter(e.target.value)}
              placeholder="Reporter"
              aria-label="Filter reporter"
            />
            <button type="submit" className="btn-secondary">
              Filter
            </button>
          </form>
        </div>

        {loading ? (
          <p className="page-subtitle">Loading investigation cases...</p>
        ) : cases.length === 0 ? (
          <p className="page-subtitle">No investigation cases match the current filters.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Case Ref</th>
                  <th>Status</th>
                  <th>Opened Via</th>
                  <th>Question</th>
                  <th>Paper / Lock</th>
                  <th>Reporter</th>
                  <th>Top Indicator</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {cases.map((c) => (
                  <tr key={c.public_id}>
                    <td className="mono">{c.case_reference}</td>
                    <td>
                      <span className={`badge ${statusBadgeClass(c.status)}`}>{c.status}</span>
                    </td>
                    <td>{c.opened_via}</td>
                    <td className="mono">{c.primary_question_public_id ?? "UNLINKED"}</td>
                    <td className="mono">
                      {c.primary_paper_public_id ?? "—"} ({c.paper_lock_status ?? "—"})
                    </td>
                    <td>
                      {c.reporter_username ?? "—"} {c.reporter_role ? `(${c.reporter_role})` : ""}
                    </td>
                    <td>
                      {c.top_match_method
                        ? `${c.top_match_method} (${((c.top_similarity_score ?? 0) * 100).toFixed(0)}%)`
                        : "Pending analysis"}
                    </td>
                    <td>
                      <Link to={`/admin/investigations/${c.public_id}`} className="btn-secondary">
                        Inspect Case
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
