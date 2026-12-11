import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  ApiError,
  cancelGenerationJob,
  createGenerationConfig,
  fetchAdminTopics,
  fetchGenerationConfigs,
  fetchGenerationJobs,
  fetchJobStatus,
  fetchPaperBatchDetail,
  fetchPaperBatches,
  fetchPapers,
  generatePaper,
  startBatchGeneration,
} from "../api/client";
import type {
  GenerationConfig,
  JobStatusInfo,
  PaperBatchDetail,
  PaperBatchSummary,
  PaperSummary,
  TopicAdmin,
} from "../api/types";

export function PaperGeneratorPage() {
  const navigate = useNavigate();

  // Phase 2 state
  const [topics, setTopics] = useState<TopicAdmin[]>([]);
  const [configs, setConfigs] = useState<GenerationConfig[]>([]);
  const [selectedConfigId, setSelectedConfigId] = useState("");
  const [jobs, setJobs] = useState<JobStatusInfo[]>([]);
  const [batches, setBatches] = useState<PaperBatchSummary[]>([]);
  const [selectedBatch, setSelectedBatch] = useState<PaperBatchDetail | null>(null);
  const [paperFilter, setPaperFilter] = useState("");
  const [paperPage, setPaperPage] = useState(1);

  // Config editor form state
  const [cfgName, setCfgName] = useState("Phase 2 Custom Config");
  const [cfgPapers, setCfgPapers] = useState(500);
  const [cfgQuestionsPerPaper, setCfgQuestionsPerPaper] = useState(90);
  const [cfgMaxPerSetter, setCfgMaxPerSetter] = useState(6);
  const [cfgFairnessTarget, setCfgFairnessTarget] = useState(0.5);
  const [cfgEasyB, setCfgEasyB] = useState(-1.0);
  const [cfgMedB, setCfgMedB] = useState(0.0);
  const [cfgHardB, setCfgHardB] = useState(1.0);
  const [cfgUsageCap, setCfgUsageCap] = useState("");
  const [cfgPairwiseOverlap, setCfgPairwiseOverlap] = useState("");
  const [cfgOverlapHard, setCfgOverlapHard] = useState(false);
  const [cfgTopicQuotas, setCfgTopicQuotas] = useState<Record<number, number>>({});

  // Batch execution state
  const [batchSeedInput, setBatchSeedInput] = useState("");
  const [activeJob, setActiveJob] = useState<JobStatusInfo | null>(null);

  // Phase 1 single paper state
  const [seedInput, setSeedInput] = useState("");
  const [papers, setPapers] = useState<PaperSummary[]>([]);

  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [tList, cList, jList, bList, pList] = await Promise.all([
        fetchAdminTopics(),
        fetchGenerationConfigs(),
        fetchGenerationJobs(),
        fetchPaperBatches(),
        fetchPapers(),
      ]);
      setTopics(tList);
      setConfigs(cList);
      setJobs(jList);
      setBatches(bList);
      setPapers(pList);

      const activeTopics = tList.filter((t) => t.is_active);
      setCfgTopicQuotas((prev) => {
        if (Object.keys(prev).length > 0) return prev;
        const init: Record<number, number> = {};
        for (const t of activeTopics) {
          init[t.id] = activeTopics.length === 10 ? 9 : 0;
        }
        return init;
      });

      if (cList.length > 0 && !selectedConfigId) {
        const preferred = cList.find((c) => c.is_active) ?? cList[0];
        setSelectedConfigId(preferred.public_id);
      }

      const running = jList.find(
        (j) => j.status === "QUEUED" || j.status === "RUNNING"
      );
      if (running) {
        setActiveJob(running);
      }

      if (bList.length > 0 && !selectedBatch) {
        const detail = await fetchPaperBatchDetail(bList[0].public_id);
        setSelectedBatch(detail);
      }
    } catch (err) {
      setError(
        err instanceof ApiError ? err.message : "Failed to load paper generation data"
      );
    } finally {
      setLoading(false);
    }
  }, [selectedBatch, selectedConfigId]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  // Poll active background job until terminal status
  useEffect(() => {
    if (
      !activeJob ||
      (activeJob.status !== "QUEUED" && activeJob.status !== "RUNNING")
    ) {
      return;
    }

    const timer = window.setInterval(async () => {
      try {
        const latest = await fetchJobStatus(activeJob.public_id);
        setActiveJob(latest);
        if (
          latest.status === "SUCCESS" ||
          latest.status === "FAILED" ||
          latest.status === "CANCELLED"
        ) {
          const [jList, bList] = await Promise.all([
            fetchGenerationJobs(),
            fetchPaperBatches(),
          ]);
          setJobs(jList);
          setBatches(bList);
          if (latest.status === "SUCCESS" && latest.batch_public_id) {
            const detail = await fetchPaperBatchDetail(latest.batch_public_id);
            setSelectedBatch(detail);
            setPaperPage(1);
            setNotice(
              `Batch completed: ${detail.summary.num_papers} papers validated.`
            );
          } else if (latest.status === "FAILED") {
            setError(latest.error_detail ?? "Batch generation failed");
          }
        }
      } catch {
        // Keep polling on transient network hiccup
      }
    }, 800);

    return () => window.clearInterval(timer);
  }, [activeJob]);

  const handleSaveConfig = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const saved = await createGenerationConfig({
        name: cfgName,
        num_papers: Number(cfgPapers),
        questions_per_paper: Number(cfgQuestionsPerPaper),
        topic_quotas: cfgTopicQuotas,
        max_per_setter: Number(cfgMaxPerSetter),
        difficulty_map: {
          EASY: Number(cfgEasyB),
          MEDIUM: Number(cfgMedB),
          HARD: Number(cfgHardB),
        },
        fairness_target_spread: Number(cfgFairnessTarget),
        max_question_usage: cfgUsageCap.trim() ? Number(cfgUsageCap) : null,
        usage_cap_buffer: 2,
        max_pairwise_overlap: cfgPairwiseOverlap.trim()
          ? Number(cfgPairwiseOverlap)
          : null,
        overlap_is_hard: cfgOverlapHard,
      });
      setConfigs((prev) => [saved, ...prev]);
      setSelectedConfigId(saved.public_id);
      setNotice(`Saved versioned config "${saved.name}" (v${saved.version}).`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to save configuration");
    } finally {
      setBusy(false);
    }
  };

  const handleStartBatch = async (event: FormEvent) => {
    event.preventDefault();
    if (!selectedConfigId) {
      setError("Select or create a GenerationConfig first.");
      return;
    }
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const trimmed = batchSeedInput.trim();
      const seed = trimmed === "" ? undefined : Number(trimmed);
      const res = await startBatchGeneration(selectedConfigId, seed);
      if (res.reused_existing && res.batch) {
        const detail = await fetchPaperBatchDetail(res.batch.public_id);
        setSelectedBatch(detail);
        setPaperPage(1);
        setNotice(
          "Identical snapshot, config, seed, and algorithm detected — returned existing reproducible batch."
        );
      } else if (res.job) {
        setActiveJob(res.job);
        setNotice("Batch generation job queued in background worker.");
      }
    } catch (err) {
      setError(
        err instanceof ApiError ? err.message : "Failed to start batch generation"
      );
    } finally {
      setBusy(false);
    }
  };

  const handleCancelJob = async (jobPublicId: string) => {
    setError(null);
    try {
      const updated = await cancelGenerationJob(jobPublicId);
      setActiveJob(updated);
      setNotice("Cancellation requested.");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to cancel job");
    }
  };

  const handleInspectBatch = async (batchPublicId: string) => {
    setError(null);
    try {
      const detail = await fetchPaperBatchDetail(batchPublicId);
      setSelectedBatch(detail);
      setPaperPage(1);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load batch");
    }
  };

  const handleGenerateSingle = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const trimmed = seedInput.trim();
      const parsedSeed = trimmed === "" ? undefined : Number(trimmed);
      const created = await generatePaper(parsedSeed);
      navigate(`/admin/papers/${created.id}`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to generate paper");
    } finally {
      setBusy(false);
    }
  };

  const filteredBatchPapers = useMemo(() => {
    if (!selectedBatch) return [];
    const q = paperFilter.trim().toLowerCase();
    if (!q) return selectedBatch.papers;
    return selectedBatch.papers.filter(
      (p) =>
        String(p.paper_index ?? "").includes(q) ||
        p.public_id.toLowerCase().includes(q) ||
        p.manifest_content_hash.toLowerCase().includes(q)
    );
  }, [paperFilter, selectedBatch]);

  const pageSize = 20;
  const totalPaperPages = Math.max(
    1,
    Math.ceil(filteredBatchPapers.length / pageSize)
  );
  const pagedBatchPapers = filteredBatchPapers.slice(
    (paperPage - 1) * pageSize,
    paperPage * pageSize
  );

  const quotaSum = Object.values(cfgTopicQuotas).reduce((a, b) => a + (b || 0), 0);

  return (
    <div>
      <div className="page-header">
        <div>
          <h2 className="page-title">Batch Paper Generation Engine</h2>
          <p className="page-subtitle">
            Configure versioned multi-paper constraints, run reproducible greedy-swap optimization, and inspect fairness, overlap, and SHA-256 manifests.
          </p>
        </div>
      </div>

      <div className="alert alert-info" role="note">
        <strong>Model Fairness Notice:</strong> Fairness metrics are computed relative to the provisional difficulty values (EASY/MEDIUM/HARD or per-question overrides, not empirically calibrated from live exam results). This measures <em>model fairness</em>, not proven psychometric fairness.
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

      {/* 1. Run Batch Generation + Live Progress */}
      <div className="panel">
        <div className="panel-header">
          <h3 className="panel-title">Run Batch Generation</h3>
        </div>
        <form className="filter-bar" onSubmit={(e) => void handleStartBatch(e)}>
          <div className="field" style={{ minWidth: 300 }}>
            <label htmlFor="batch_config">Versioned Generation Config</label>
            <select
              id="batch_config"
              className="select"
              value={selectedConfigId}
              onChange={(e) => setSelectedConfigId(e.target.value)}
            >
              {configs.length === 0 && <option value="">No configs saved</option>}
              {configs.map((c) => (
                <option key={c.public_id} value={c.public_id}>
                  {c.name} v{c.version} ({c.num_papers} papers x {c.questions_per_paper} Qs, max/setter {c.max_per_setter})
                </option>
              ))}
            </select>
          </div>
          <div className="field" style={{ minWidth: 220 }}>
            <label htmlFor="batch_seed">Deterministic Seed (optional)</label>
            <input
              id="batch_seed"
              type="number"
              min={0}
              max={2147483647}
              className="input"
              placeholder="Random recorded seed"
              value={batchSeedInput}
              onChange={(e) => setBatchSeedInput(e.target.value)}
            />
          </div>
          <button type="submit" className="btn btn-primary" disabled={busy || configs.length === 0}>
            {busy ? "Submitting..." : "Generate Batch"}
          </button>
        </form>

        {activeJob && (
          <div className="panel" style={{ marginBottom: 0, backgroundColor: "var(--bg-elevated)" }}>
            <div className="panel-header">
              <div>
                <strong>Job Status:</strong>{" "}
                <span
                  className={
                    activeJob.status === "SUCCESS"
                      ? "badge badge-approved"
                      : activeJob.status === "FAILED" || activeJob.status === "CANCELLED"
                        ? "badge badge-rejected"
                        : "badge badge-pending"
                  }
                >
                  {activeJob.status}
                </span>{" "}
                <span className="mono">
                  ({activeJob.progress_done} / {activeJob.progress_total})
                </span>
              </div>
              {(activeJob.status === "QUEUED" || activeJob.status === "RUNNING") && (
                <button
                  type="button"
                  className="btn btn-sm btn-danger"
                  onClick={() => void handleCancelJob(activeJob.public_id)}
                >
                  Cancel Job
                </button>
              )}
            </div>
            {activeJob.stage_message && <p style={{ margin: "4px 0" }}>{activeJob.stage_message}</p>}
            {activeJob.error_detail && (
              <div className="alert alert-error" style={{ marginTop: 8, marginBottom: 0 }}>
                {activeJob.error_detail}
              </div>
            )}
          </div>
        )}
      </div>

      {/* 2. Versioned GenerationConfig Builder */}
      <div className="panel">
        <div className="panel-header">
          <h3 className="panel-title">Create Versioned GenerationConfig</h3>
          <span className="badge badge-neutral">
            Quota sum: {quotaSum} / {cfgQuestionsPerPaper}
          </span>
        </div>
        <form className="form-grid" onSubmit={(e) => void handleSaveConfig(e)}>
          <div className="form-row-2">
            <div className="field">
              <label htmlFor="cfg_name">Config Name</label>
              <input
                id="cfg_name"
                className="input"
                value={cfgName}
                onChange={(e) => setCfgName(e.target.value)}
                required
              />
            </div>
            <div className="field">
              <label htmlFor="cfg_num_papers">Papers in Batch</label>
              <input
                id="cfg_num_papers"
                type="number"
                min={1}
                max={5000}
                className="input"
                value={cfgPapers}
                onChange={(e) => setCfgPapers(Number(e.target.value))}
                required
              />
            </div>
            <div className="field">
              <label htmlFor="cfg_qpp">Questions Per Paper</label>
              <input
                id="cfg_qpp"
                type="number"
                min={1}
                max={500}
                className="input"
                value={cfgQuestionsPerPaper}
                onChange={(e) => setCfgQuestionsPerPaper(Number(e.target.value))}
                required
              />
            </div>
            <div className="field">
              <label htmlFor="cfg_max_setter">Max Questions Per Setter</label>
              <input
                id="cfg_max_setter"
                type="number"
                min={1}
                max={500}
                className="input"
                value={cfgMaxPerSetter}
                onChange={(e) => setCfgMaxPerSetter(Number(e.target.value))}
                required
              />
            </div>
            <div className="field">
              <label htmlFor="cfg_fairness">Fairness Spread Target (marks)</label>
              <input
                id="cfg_fairness"
                type="number"
                step="0.05"
                min={0.01}
                className="input"
                value={cfgFairnessTarget}
                onChange={(e) => setCfgFairnessTarget(Number(e.target.value))}
                required
              />
            </div>
            <div className="field">
              <label htmlFor="cfg_usage_cap">Question Usage Cap (blank = ceil(avg)+2)</label>
              <input
                id="cfg_usage_cap"
                type="number"
                min={1}
                className="input"
                value={cfgUsageCap}
                onChange={(e) => setCfgUsageCap(e.target.value)}
                placeholder="Auto: ceil(avg) + 2"
              />
            </div>
            <div className="field">
              <label htmlFor="cfg_pairwise">Max Pairwise Overlap (optional)</label>
              <input
                id="cfg_pairwise"
                type="number"
                min={0}
                className="input"
                value={cfgPairwiseOverlap}
                onChange={(e) => setCfgPairwiseOverlap(e.target.value)}
                placeholder="Soft / optional"
              />
            </div>
            <div className="field" style={{ justifyContent: "flex-end" }}>
              <label>
                <input
                  type="checkbox"
                  checked={cfgOverlapHard}
                  onChange={(e) => setCfgOverlapHard(e.target.checked)}
                />{" "}
                Enforce usage & pairwise overlap as HARD constraints
              </label>
            </div>
          </div>

          <div className="form-row-2">
            <div className="field">
              <label htmlFor="cfg_easy_b">Difficulty Mapping: EASY (b)</label>
              <input
                id="cfg_easy_b"
                type="number"
                step="0.1"
                className="input"
                value={cfgEasyB}
                onChange={(e) => setCfgEasyB(Number(e.target.value))}
              />
            </div>
            <div className="field">
              <label htmlFor="cfg_med_b">Difficulty Mapping: MEDIUM (b)</label>
              <input
                id="cfg_med_b"
                type="number"
                step="0.1"
                className="input"
                value={cfgMedB}
                onChange={(e) => setCfgMedB(Number(e.target.value))}
              />
            </div>
            <div className="field">
              <label htmlFor="cfg_hard_b">Difficulty Mapping: HARD (b)</label>
              <input
                id="cfg_hard_b"
                type="number"
                step="0.1"
                className="input"
                value={cfgHardB}
                onChange={(e) => setCfgHardB(Number(e.target.value))}
              />
            </div>
          </div>

          <div>
            <p style={{ fontWeight: 600, marginBottom: 8 }}>Per-Topic Quotas</p>
            <div className="card-grid" style={{ marginBottom: 0 }}>
              {topics
                .filter((t) => t.is_active)
                .map((t) => (
                  <div key={t.id} className="field">
                    <label htmlFor={`topic_quota_${t.id}`}>{t.name}</label>
                    <input
                      id={`topic_quota_${t.id}`}
                      type="number"
                      min={0}
                      className="input"
                      value={cfgTopicQuotas[t.id] ?? 0}
                      onChange={(e) =>
                        setCfgTopicQuotas((prev) => ({
                          ...prev,
                          [t.id]: Number(e.target.value),
                        }))
                      }
                    />
                  </div>
                ))}
            </div>
          </div>

          <div>
            <button type="submit" className="btn btn-primary" disabled={busy}>
              Save Versioned Config
            </button>
          </div>
        </form>
      </div>

      {/* 3. Selected Batch Fairness, Overlap & Paper Browser */}
      {selectedBatch && (
        <div className="panel">
          <div className="panel-header">
            <div>
              <h3 className="panel-title">
                Batch Report — {selectedBatch.summary.num_papers} Papers x{" "}
                {selectedBatch.summary.questions_per_paper} Questions
              </h3>
              <p className="page-subtitle mono">
                Algorithm: {selectedBatch.summary.algorithm_version} | Seed:{" "}
                {selectedBatch.summary.seed} | Duration:{" "}
                {selectedBatch.summary.duration_ms} ms
              </p>
            </div>
            <span
              className={
                selectedBatch.summary.overall_fairness_target_met
                  ? "badge badge-approved"
                  : "badge badge-rejected"
              }
            >
              FAIRNESS TARGET MET:{" "}
              {selectedBatch.summary.overall_fairness_target_met ? "YES" : "NO"}
            </span>
          </div>

          {selectedBatch.summary.fairness_explanation && (
            <div className="alert alert-error">
              {selectedBatch.summary.fairness_explanation}
            </div>
          )}

          <div className="table-wrap" style={{ marginBottom: 16 }}>
            <table>
              <thead>
                <tr>
                  <th>Ability (a)</th>
                  <th>Min Expected Score</th>
                  <th>Max Expected Score</th>
                  <th>Mean Score</th>
                  <th>Spread</th>
                  <th>Target</th>
                  <th>Target Met</th>
                </tr>
              </thead>
              <tbody>
                {selectedBatch.summary.fairness_by_ability.map((f) => (
                  <tr key={f.ability}>
                    <td className="mono">{f.ability > 0 ? `+${f.ability}` : f.ability}</td>
                    <td className="mono">{f.min_score.toFixed(4)}</td>
                    <td className="mono">{f.max_score.toFixed(4)}</td>
                    <td className="mono">{f.mean_score.toFixed(4)}</td>
                    <td className="mono">{f.spread.toFixed(4)}</td>
                    <td className="mono">{f.target_spread.toFixed(2)}</td>
                    <td>
                      <span
                        className={
                          f.target_met ? "badge badge-approved" : "badge badge-rejected"
                        }
                      >
                        {f.target_met ? "YES" : "NO"}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="card-grid">
            <div className="card">
              <div className="card-label">Usage Min / Max</div>
              <div className="card-value mono">
                {selectedBatch.summary.overlap_stats.usage_min} /{" "}
                {selectedBatch.summary.overlap_stats.usage_max}
              </div>
            </div>
            <div className="card">
              <div className="card-label">Max Pairwise Overlap</div>
              <div className="card-value mono">
                {selectedBatch.summary.overlap_stats.max_pairwise_overlap}
              </div>
            </div>
            <div className="card">
              <div className="card-label">Difficulty Mix (Batch)</div>
              <div className="mono" style={{ marginTop: 6 }}>
                {Object.entries(selectedBatch.summary.difficulty_distribution)
                  .map(([k, v]) => `${k}: ${v}`)
                  .join(" | ")}
              </div>
            </div>
          </div>

          <p className="mono">
            <strong>Snapshot Hash:</strong> {selectedBatch.summary.snapshot_hash}
          </p>
          <p className="mono">
            <strong>Idempotency Key:</strong> {selectedBatch.summary.idempotency_key}
          </p>

          <div className="filter-bar" style={{ marginTop: 16 }}>
            <div className="field" style={{ minWidth: 260 }}>
              <label htmlFor="filter_batch_papers">Filter Papers (# or UUID/Hash)</label>
              <input
                id="filter_batch_papers"
                className="input"
                value={paperFilter}
                onChange={(e) => {
                  setPaperFilter(e.target.value);
                  setPaperPage(1);
                }}
                placeholder="e.g. 1 or hash prefix..."
              />
            </div>
          </div>

          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Paper #</th>
                  <th>Unique Paper Key / ID</th>
                  <th>Status Badges</th>
                  <th>Expected Scores (-1 / 0 / +1)</th>
                  <th>Encryption</th>
                  <th>Contributing Setters</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {pagedBatchPapers.map((p) => (
                  <tr key={p.public_id}>
                    <td className="mono">
                      #{p.paper_index} (v{p.version_number ?? 1})
                    </td>
                    <td className="mono">
                      <div>{p.unique_paper_key ?? p.public_id.slice(0, 14)}</div>
                      <div className="actions-row" style={{ gap: "0.35rem", marginTop: "0.2rem" }}>
                        <small>{p.public_id.slice(0, 12)}...</small>
                        {p.unique_paper_key && (
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() => void navigator.clipboard?.writeText(p.unique_paper_key!)}
                          >
                            Copy Key
                          </button>
                        )}
                      </div>
                    </td>
                    <td>
                      <div className="actions-row" style={{ gap: "0.25rem", flexWrap: "wrap" }}>
                        {p.setter_limit_violation_badge && (
                          <span className="badge badge-pending">
                            {p.setter_limit_violation_badge}
                          </span>
                        )}
                        {p.is_paper_leaked && (
                          <span className="badge badge-rejected">PAPER LEAKED</span>
                        )}
                        {p.leak_status && p.leak_status !== "NONE" && (
                          <span className="badge badge-rejected">{p.leak_status}</span>
                        )}
                        {p.recovery_status && p.recovery_status !== "NONE" && (
                          <span className="badge badge-neutral">{p.recovery_status}</span>
                        )}
                        {!p.setter_limit_violation_badge &&
                          !p.is_paper_leaked &&
                          (!p.leak_status || p.leak_status === "NONE") && (
                            <span className="badge badge-approved">CLEAN</span>
                          )}
                      </div>
                    </td>
                    <td className="mono">
                      {p.expected_scores["-1"]} / {p.expected_scores["0"]} /{" "}
                      {p.expected_scores["+1"]}
                    </td>
                    <td>
                      <span
                        className={
                          p.is_encrypted ? "badge badge-approved" : "badge badge-neutral"
                        }
                      >
                        {p.is_encrypted ? "AES-GCM" : "PLAIN"}
                      </span>
                    </td>
                    <td style={{ textAlign: "right" }}>
                      {p.contributing_setters && p.contributing_setters.length > 0
                        ? p.contributing_setters
                            .map((s) => `${s.setter_username} (${s.question_count})`)
                            .join(", ")
                        : "—"}
                    </td>
                    <td>
                      <Link
                        to={`/admin/batch-papers/${p.public_id}`}
                        className="btn btn-sm btn-primary"
                      >
                        Inspect &amp; Verify
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="pagination">
            <span>
              Page {paperPage} of {totalPaperPages} ({filteredBatchPapers.length} papers)
            </span>
            <div className="actions-row">
              <button
                type="button"
                className="btn btn-sm"
                disabled={paperPage <= 1}
                onClick={() => setPaperPage((p) => Math.max(1, p - 1))}
              >
                Previous
              </button>
              <button
                type="button"
                className="btn btn-sm"
                disabled={paperPage >= totalPaperPages}
                onClick={() => setPaperPage((p) => p + 1)}
              >
                Next
              </button>
            </div>
          </div>
        </div>
      )}

      {/* 4. Historical Batches & Jobs */}
      {batches.length > 0 && (
        <div className="panel">
          <div className="panel-header">
            <h3 className="panel-title">Generated Batches</h3>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Papers</th>
                  <th>Seed</th>
                  <th>Fairness Met</th>
                  <th>Max Overlap</th>
                  <th>Duration</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {batches.map((b) => (
                  <tr key={b.public_id}>
                    <td className="mono">
                      {b.num_papers} x {b.questions_per_paper}
                    </td>
                    <td className="mono">{b.seed}</td>
                    <td>
                      <span
                        className={
                          b.overall_fairness_target_met
                            ? "badge badge-approved"
                            : "badge badge-rejected"
                        }
                      >
                        {b.overall_fairness_target_met ? "YES" : "NO"}
                      </span>
                    </td>
                    <td className="mono">{b.overlap_stats.max_pairwise_overlap}</td>
                    <td className="mono">{b.duration_ms} ms</td>
                    <td>
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => void handleInspectBatch(b.public_id)}
                      >
                        Load Report
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {jobs.length > 0 && (
        <div className="panel">
          <div className="panel-header">
            <h3 className="panel-title">Recent Generation Jobs</h3>
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Status</th>
                  <th>Progress</th>
                  <th>Message</th>
                  <th>Error</th>
                </tr>
              </thead>
              <tbody>
                {jobs.slice(0, 10).map((j) => (
                  <tr key={j.public_id}>
                    <td>
                      <span className="badge badge-neutral">{j.status}</span>
                    </td>
                    <td className="mono">
                      {j.progress_done} / {j.progress_total}
                    </td>
                    <td>{j.stage_message ?? "—"}</td>
                    <td>{j.error_detail ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* 5. Phase 1 Single-Paper Generator (preserved) */}
      <div className="panel">
        <div className="panel-header">
          <h3 className="panel-title">Single Examination Paper Generator (Phase 1)</h3>
        </div>
        <form className="filter-bar" onSubmit={(e) => void handleGenerateSingle(e)}>
          <div className="field" style={{ minWidth: 260 }}>
            <label htmlFor="random_seed">
              Random Seed (optional, recorded for reproducibility)
            </label>
            <input
              id="random_seed"
              type="number"
              min={0}
              max={2147483647}
              className="input"
              placeholder="Leave blank for random seed"
              value={seedInput}
              onChange={(e) => setSeedInput(e.target.value)}
            />
          </div>
          <button type="submit" className="btn" disabled={busy}>
            Generate Single Paper
          </button>
        </form>

        {loading ? (
          <p>Loading papers...</p>
        ) : papers.length === 0 ? (
          <p>No single papers generated yet.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Paper ID / Key</th>
                  <th>Badges</th>
                  <th>Questions</th>
                  <th>Seed</th>
                  <th>Contributing Setters</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {papers.slice(0, 15).map((p) => (
                  <tr key={p.id}>
                    <td className="mono">
                      <div>
                        #{p.id} (v{p.version_number ?? 1})
                      </div>
                      {p.unique_paper_key && (
                        <div className="actions-row" style={{ gap: "0.35rem", marginTop: "0.2rem" }}>
                          <small>{p.unique_paper_key}</small>
                          <button
                            type="button"
                            className="btn btn-sm"
                            onClick={() => void navigator.clipboard?.writeText(p.unique_paper_key!)}
                          >
                            Copy Key
                          </button>
                        </div>
                      )}
                    </td>
                    <td>
                      <div className="actions-row" style={{ gap: "0.25rem", flexWrap: "wrap" }}>
                        {p.setter_limit_violation_badge && (
                          <span className="badge badge-pending">
                            {p.setter_limit_violation_badge}
                          </span>
                        )}
                        {p.is_paper_leaked && (
                          <span className="badge badge-rejected">PAPER LEAKED</span>
                        )}
                        {p.leak_status && p.leak_status !== "NONE" && (
                          <span className="badge badge-rejected">{p.leak_status}</span>
                        )}
                        {!p.setter_limit_violation_badge &&
                          !p.is_paper_leaked &&
                          (!p.leak_status || p.leak_status === "NONE") && (
                            <span className="badge badge-approved">CLEAN</span>
                          )}
                      </div>
                    </td>
                    <td>{p.question_count}</td>
                    <td className="mono">{p.random_seed}</td>
                    <td style={{ textAlign: "right" }}>
                      {p.contributing_setters && p.contributing_setters.length > 0
                        ? p.contributing_setters
                            .map((s) => `${s.setter_username} (${s.question_count})`)
                            .join(", ")
                        : p.creator_username}
                    </td>
                    <td>
                      <Link
                        to={`/admin/papers/${p.id}`}
                        className="btn btn-sm btn-primary"
                      >
                        View &amp; Verify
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
