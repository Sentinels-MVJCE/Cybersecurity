import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  addAssignmentsToSession,
  ApiError,
  createExamSessionWithAssignments,
  fetchEligibleBatches,
  fetchEligibleBatchPapers,
  fetchExamCentres,
  fetchExamSessions,
} from "../api/client";
import type {
  EligibleBatch,
  EligibleBatchPaper,
  ExamCentre,
  ExamSessionSummary,
  ReleasePolicy,
} from "../api/types";
import {
  COMMON_IANA_TIMEZONES,
  formatInTimezone,
  getDateInTimezone,
  validateScheduleInputs,
} from "../utils/phase3Validation";

function defaultFutureSchedule() {
  const start = new Date(Date.now() + 24 * 60 * 60 * 1000);
  start.setUTCMinutes(0, 0, 0);
  const end = new Date(start.getTime() + 90 * 60 * 1000);
  const startIso = start.toISOString().replace(".000Z", "Z");
  const endIso = end.toISOString().replace(".000Z", "Z");
  const tz = "Asia/Kolkata";
  return {
    startIso,
    endIso,
    tz,
    examDate: getDateInTimezone(startIso, tz) ?? startIso.slice(0, 10),
    duration: 90,
  };
}

export function AssignmentWizardPage() {
  const navigate = useNavigate();
  const defaults = useMemo(() => defaultFutureSchedule(), []);

  const [step, setStep] = useState(1);

  const [batches, setBatches] = useState<EligibleBatch[]>([]);
  const [papers, setPapers] = useState<EligibleBatchPaper[]>([]);
  const [centres, setCentres] = useState<ExamCentre[]>([]);
  const [existingSessions, setExistingSessions] = useState<ExamSessionSummary[]>([]);

  const [selectedBatchId, setSelectedBatchId] = useState("");
  const [selectedPaperIds, setSelectedPaperIds] = useState<string[]>([]);
  const [selectedCentreId, setSelectedCentreId] = useState("");

  const [sessionMode, setSessionMode] = useState<"new" | "existing">("new");
  const [existingSessionId, setExistingSessionId] = useState("");

  const [title, setTitle] = useState("");
  const [timezoneName, setTimezoneName] = useState(defaults.tz);
  const [examDate, setExamDate] = useState(defaults.examDate);
  const [startUtcIso, setStartUtcIso] = useState(defaults.startIso);
  const [durationMinutes, setDurationMinutes] = useState(defaults.duration);
  const [endUtcIso, setEndUtcIso] = useState(defaults.endIso);

  const [earlyUnlockMinutes, setEarlyUnlockMinutes] = useState("15");
  const [lateEntryMinutes, setLateEntryMinutes] = useState("15");
  const [requireDualCustody, setRequireDualCustody] = useState(true);
  const [policyNotes, setPolicyNotes] = useState("");

  const [loadingInit, setLoadingInit] = useState(true);
  const [loadingPapers, setLoadingPapers] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});

  useEffect(() => {
    void (async () => {
      setLoadingInit(true);
      setError(null);
      try {
        const [bList, cRes, sRes] = await Promise.all([
          fetchEligibleBatches(),
          fetchExamCentres({ isActive: true, page: 1, pageSize: 100 }),
          fetchExamSessions(1, 50),
        ]);
        setBatches(bList);
        setCentres(cRes.items);
        setExistingSessions(sRes.items);
        if (bList.length > 0) setSelectedBatchId(bList[0].public_id);
        if (cRes.items.length > 0) setSelectedCentreId(cRes.items[0].public_id);
        if (sRes.items.length > 0) setExistingSessionId(sRes.items[0].public_id);
      } catch (err) {
        setError(
          err instanceof ApiError ? err.message : "Failed to load wizard prerequisites"
        );
      } finally {
        setLoadingInit(false);
      }
    })();
  }, []);

  useEffect(() => {
    if (!selectedBatchId) {
      setPapers([]);
      setSelectedPaperIds([]);
      return;
    }
    void (async () => {
      setLoadingPapers(true);
      setError(null);
      try {
        const pList = await fetchEligibleBatchPapers(selectedBatchId);
        setPapers(pList);
        setSelectedPaperIds([]);
      } catch (err) {
        setError(
          err instanceof ApiError ? err.message : "Failed to load papers for batch"
        );
      } finally {
        setLoadingPapers(false);
      }
    })();
  }, [selectedBatchId]);

  const recomputeFromStartAndDuration = (nextStart: string, nextDuration: number, nextTz: string) => {
    const startMs = Date.parse(nextStart);
    if (!Number.isNaN(startMs) && nextDuration >= 1 && nextDuration <= 1440) {
      const nextEnd = new Date(startMs + nextDuration * 60000)
        .toISOString()
        .replace(".000Z", "Z");
      setEndUtcIso(nextEnd);
      const localDate = getDateInTimezone(nextStart, nextTz);
      if (localDate) setExamDate(localDate);
    }
  };

  const selectedBatch = batches.find((b) => b.public_id === selectedBatchId) ?? null;
  const selectedCentre = centres.find((c) => c.public_id === selectedCentreId) ?? null;
  const selectedExistingSession =
    existingSessions.find((s) => s.public_id === existingSessionId) ?? null;

  const togglePaper = (paperPublicId: string) => {
    setSelectedPaperIds((prev) =>
      prev.includes(paperPublicId)
        ? prev.filter((id) => id !== paperPublicId)
        : [...prev, paperPublicId]
    );
  };

  const handleNextFromStep = (currentStep: number) => {
    setError(null);
    setFieldErrors({});
    if (currentStep === 1 && !selectedBatchId) {
      setError("Select a completed SUCCESS batch to continue.");
      return;
    }
    if (currentStep === 2 && selectedPaperIds.length === 0) {
      setError("Select at least one paper from the batch.");
      return;
    }
    if (currentStep === 3 && !selectedCentreId) {
      setError("Select an active exam centre.");
      return;
    }
    if (currentStep === 4) {
      if (sessionMode === "existing") {
        if (!existingSessionId) {
          setError("Select an existing exam session.");
          return;
        }
      } else {
        const errs = validateScheduleInputs({
          title,
          timezone: timezoneName,
          examDate,
          startUtcIso,
          endUtcIso,
          durationMinutes,
          requireFuture: true,
        });
        if (Object.keys(errs).length > 0) {
          setFieldErrors(errs);
          return;
        }
      }
    }
    setStep(currentStep + 1);
  };

  const buildReleasePolicy = (): ReleasePolicy | null => {
    const policy: ReleasePolicy = {
      require_dual_custody: requireDualCustody,
    };
    if (earlyUnlockMinutes.trim() !== "") {
      policy.early_unlock_minutes = Number(earlyUnlockMinutes);
    }
    if (lateEntryMinutes.trim() !== "") {
      policy.allow_late_entry_minutes = Number(lateEntryMinutes);
    }
    if (policyNotes.trim()) {
      policy.notes = policyNotes.trim();
    }
    return policy;
  };

  const handleConfirmSubmit = async () => {
    setError(null);
    setFieldErrors({});
    setBusy(true);
    try {
      const releasePolicy = buildReleasePolicy();
      if (sessionMode === "existing" && existingSessionId) {
        const res = await addAssignmentsToSession(existingSessionId, {
          batch_public_id: selectedBatchId,
          centre_public_id: selectedCentreId,
          paper_public_ids: selectedPaperIds,
          release_policy: releasePolicy,
        });
        const newest = res.assignments[res.assignments.length - 1];
        if (newest) {
          navigate(`/admin/assignments/${newest.public_id}`);
          return;
        }
        navigate("/admin/assignments");
      } else {
        const res = await createExamSessionWithAssignments({
          title: title.trim(),
          exam_date: examDate,
          start_utc: startUtcIso.trim(),
          end_utc: endUtcIso.trim(),
          timezone: timezoneName.trim(),
          duration_minutes: durationMinutes,
          batch_public_id: selectedBatchId,
          centre_public_id: selectedCentreId,
          paper_public_ids: selectedPaperIds,
          release_policy: releasePolicy,
        });
        const first = res.assignments[0];
        if (first) {
          navigate(`/admin/assignments/${first.public_id}`);
          return;
        }
        navigate("/admin/assignments");
      }
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
        if (Object.keys(err.fieldErrors).length > 0) {
          setFieldErrors(err.fieldErrors);
        }
      } else {
        setError("Failed to create exam session assignments");
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <h2 className="page-title">Assignment Creation Wizard</h2>
          <p className="page-subtitle">
            Bind verified SUCCESS batch papers to an active examination centre atomically.
          </p>
        </div>
        <Link to="/admin/assignments" className="btn">
          Back to Assignments
        </Link>
      </div>

      <div className="actions-row" style={{ marginBottom: 16 }}>
        {[
          [1, "1. Batch"],
          [2, "2. Papers"],
          [3, "3. Centre"],
          [4, "4. Schedule & Policy"],
          [5, "5. Review & Confirm"],
        ].map(([num, label]) => (
          <span
            key={num}
            className={
              step === num
                ? "badge badge-approved"
                : step > Number(num)
                  ? "badge badge-pending"
                  : "badge badge-neutral"
            }
          >
            {label}
          </span>
        ))}
      </div>

      {error && (
        <div className="alert alert-error" role="alert">
          {error}
        </div>
      )}

      {loadingInit ? (
        <div className="panel">Loading eligible batches and active centres...</div>
      ) : (
        <div className="panel">
          {step === 1 && (
            <div className="form-grid">
              <h3 className="panel-title">Step 1: Select Verified SUCCESS Batch</h3>
              {batches.length === 0 ? (
                <div className="alert alert-info">
                  No completed SUCCESS batches exist yet.{" "}
                  <Link to="/admin/papers">Generate a Phase 2 batch first.</Link>
                </div>
              ) : (
                <>
                  <div className="field">
                    <label htmlFor="wizard_batch_select">Eligible Paper Batch</label>
                    <select
                      id="wizard_batch_select"
                      className="select"
                      value={selectedBatchId}
                      onChange={(e) => setSelectedBatchId(e.target.value)}
                    >
                      {batches.map((b) => (
                        <option key={b.public_id} value={b.public_id}>
                          {b.config_name} v{b.config_version} — {b.num_papers} paper(s),{" "}
                          {b.questions_per_paper} Qs, seed {b.seed} ({b.job_status})
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="actions-row">
                    <button
                      type="button"
                      className="btn btn-primary"
                      onClick={() => handleNextFromStep(1)}
                    >
                      Next: Select Papers
                    </button>
                  </div>
                </>
              )}
            </div>
          )}

          {step === 2 && (
            <div className="form-grid">
              <div className="panel-header">
                <h3 className="panel-title">
                  Step 2: Select Papers ({selectedPaperIds.length} selected)
                </h3>
                <div className="actions-row">
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => setSelectedPaperIds(papers.map((p) => p.public_id))}
                  >
                    Select All
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => setSelectedPaperIds([])}
                  >
                    Clear
                  </button>
                </div>
              </div>

              {loadingPapers ? (
                <p>Loading papers from batch...</p>
              ) : papers.length === 0 ? (
                <p>No papers found in this batch.</p>
              ) : (
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Select</th>
                        <th>Paper</th>
                        <th>Manifest Content Hash</th>
                        <th>Paper Content Hash</th>
                      </tr>
                    </thead>
                    <tbody>
                      {papers.map((p) => (
                        <tr key={p.public_id}>
                          <td>
                            <input
                              type="checkbox"
                              aria-label={`Select Paper #${p.paper_index ?? p.public_id}`}
                              checked={selectedPaperIds.includes(p.public_id)}
                              onChange={() => togglePaper(p.public_id)}
                            />
                          </td>
                          <td className="mono">
                            Paper #{p.paper_index ?? "?"} ({p.public_id.slice(0, 8)})
                          </td>
                          <td className="mono">
                            {p.manifest_content_hash.slice(0, 20)}...
                          </td>
                          <td className="mono">
                            {p.paper_content_hash.slice(0, 20)}...
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              <div className="actions-row">
                <button type="button" className="btn" onClick={() => setStep(1)}>
                  Back
                </button>
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={() => handleNextFromStep(2)}
                >
                  Next: Select Active Centre
                </button>
              </div>
            </div>
          )}

          {step === 3 && (
            <div className="form-grid">
              <h3 className="panel-title">Step 3: Select Active Examination Centre</h3>
              {centres.length === 0 ? (
                <div className="alert alert-error">
                  No active exam centres found.{" "}
                  <Link to="/admin/centres">Register or activate a centre first.</Link>
                </div>
              ) : (
                <>
                  <div className="field">
                    <label htmlFor="wizard_centre_select">Target Active Centre</label>
                    <select
                      id="wizard_centre_select"
                      className="select"
                      value={selectedCentreId}
                      onChange={(e) => setSelectedCentreId(e.target.value)}
                    >
                      {centres.map((c) => (
                        <option key={c.public_id} value={c.public_id}>
                          {c.centre_code} — {c.name} ({c.city}, {c.state})
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="actions-row">
                    <button type="button" className="btn" onClick={() => setStep(2)}>
                      Back
                    </button>
                    <button
                      type="button"
                      className="btn btn-primary"
                      onClick={() => handleNextFromStep(3)}
                    >
                      Next: Schedule & Policy
                    </button>
                  </div>
                </>
              )}
            </div>
          )}

          {step === 4 && (
            <div className="form-grid">
              <h3 className="panel-title">Step 4: Exam Session Schedule & Release Policy</h3>

              {existingSessions.length > 0 && (
                <div className="actions-row">
                  <label className="actions-row" style={{ cursor: "pointer" }}>
                    <input
                      type="radio"
                      name="sessionMode"
                      checked={sessionMode === "new"}
                      onChange={() => setSessionMode("new")}
                    />
                    <span>Create New Exam Session</span>
                  </label>
                  <label className="actions-row" style={{ cursor: "pointer" }}>
                    <input
                      type="radio"
                      name="sessionMode"
                      checked={sessionMode === "existing"}
                      onChange={() => setSessionMode("existing")}
                    />
                    <span>Add to Existing Exam Session</span>
                  </label>
                </div>
              )}

              {sessionMode === "existing" ? (
                <div className="field">
                  <label htmlFor="wizard_existing_session">Existing Exam Session</label>
                  <select
                    id="wizard_existing_session"
                    className="select"
                    value={existingSessionId}
                    onChange={(e) => setExistingSessionId(e.target.value)}
                  >
                    {existingSessions.map((s) => (
                      <option key={s.public_id} value={s.public_id}>
                        {s.title} — {s.exam_date} ({s.timezone}, {s.duration_minutes} min)
                      </option>
                    ))}
                  </select>
                </div>
              ) : (
                <>
                  <div className="form-row-2">
                    <div className="field">
                      <label htmlFor="wizard_session_title">Session Title</label>
                      <input
                        id="wizard_session_title"
                        className="input"
                        value={title}
                        onChange={(e) => setTitle(e.target.value)}
                        placeholder="National Cybersecurity Entrance Morning Shift"
                      />
                      {fieldErrors.title && (
                        <span className="field-error">{fieldErrors.title}</span>
                      )}
                    </div>
                    <div className="field">
                      <label htmlFor="wizard_timezone">IANA Timezone</label>
                      <input
                        id="wizard_timezone"
                        list="iana-tz-options"
                        className="input"
                        value={timezoneName}
                        onChange={(e) => {
                          const tz = e.target.value;
                          setTimezoneName(tz);
                          const localDate = getDateInTimezone(startUtcIso, tz);
                          if (localDate) setExamDate(localDate);
                        }}
                      />
                      <datalist id="iana-tz-options">
                        {COMMON_IANA_TIMEZONES.map((tz) => (
                          <option key={tz} value={tz} />
                        ))}
                      </datalist>
                      {fieldErrors.timezone && (
                        <span className="field-error">{fieldErrors.timezone}</span>
                      )}
                    </div>
                  </div>

                  <div className="form-row-2">
                    <div className="field">
                      <label htmlFor="wizard_start_utc">Start Time (UTC ISO-8601)</label>
                      <input
                        id="wizard_start_utc"
                        className="input mono"
                        value={startUtcIso}
                        onChange={(e) => {
                          setStartUtcIso(e.target.value);
                          recomputeFromStartAndDuration(
                            e.target.value,
                            durationMinutes,
                            timezoneName
                          );
                        }}
                      />
                      {fieldErrors.start_utc && (
                        <span className="field-error">{fieldErrors.start_utc}</span>
                      )}
                    </div>
                    <div className="field">
                      <label htmlFor="wizard_duration">Duration (Minutes)</label>
                      <input
                        id="wizard_duration"
                        type="number"
                        min={1}
                        max={1440}
                        className="input"
                        value={durationMinutes}
                        onChange={(e) => {
                          const dur = Number(e.target.value);
                          setDurationMinutes(dur);
                          recomputeFromStartAndDuration(startUtcIso, dur, timezoneName);
                        }}
                      />
                      {fieldErrors.duration_minutes && (
                        <span className="field-error">
                          {fieldErrors.duration_minutes}
                        </span>
                      )}
                    </div>
                  </div>

                  <div className="form-row-2">
                    <div className="field">
                      <label htmlFor="wizard_end_utc">End Time (UTC ISO-8601)</label>
                      <input
                        id="wizard_end_utc"
                        className="input mono"
                        value={endUtcIso}
                        onChange={(e) => setEndUtcIso(e.target.value)}
                      />
                      {fieldErrors.end_utc && (
                        <span className="field-error">{fieldErrors.end_utc}</span>
                      )}
                    </div>
                    <div className="field">
                      <label htmlFor="wizard_exam_date">
                        Exam Date (in selected timezone)
                      </label>
                      <input
                        id="wizard_exam_date"
                        type="date"
                        className="input"
                        value={examDate}
                        onChange={(e) => setExamDate(e.target.value)}
                      />
                      {fieldErrors.exam_date && (
                        <span className="field-error">{fieldErrors.exam_date}</span>
                      )}
                    </div>
                  </div>

                  <div className="alert alert-info">
                    Local preview: <strong>{formatInTimezone(startUtcIso, timezoneName)}</strong>{" "}
                    → <strong>{formatInTimezone(endUtcIso, timezoneName)}</strong>
                  </div>
                </>
              )}

              <div className="form-row-2">
                <div className="field">
                  <label htmlFor="wizard_early_unlock">
                    Policy: Early Unlock Window (minutes)
                  </label>
                  <input
                    id="wizard_early_unlock"
                    type="number"
                    min={0}
                    max={120}
                    className="input"
                    value={earlyUnlockMinutes}
                    onChange={(e) => setEarlyUnlockMinutes(e.target.value)}
                  />
                </div>
                <div className="field">
                  <label htmlFor="wizard_late_entry">
                    Policy: Late Entry Cutoff (minutes)
                  </label>
                  <input
                    id="wizard_late_entry"
                    type="number"
                    min={0}
                    max={60}
                    className="input"
                    value={lateEntryMinutes}
                    onChange={(e) => setLateEntryMinutes(e.target.value)}
                  />
                </div>
              </div>

              <label className="actions-row" style={{ cursor: "pointer" }}>
                <input
                  type="checkbox"
                  checked={requireDualCustody}
                  onChange={(e) => setRequireDualCustody(e.target.checked)}
                />
                <span>Require dual-custody verification for release policy</span>
              </label>

              <div className="field">
                <label htmlFor="wizard_policy_notes">Release Policy Notes (optional)</label>
                <input
                  id="wizard_policy_notes"
                  className="input"
                  value={policyNotes}
                  onChange={(e) => setPolicyNotes(e.target.value)}
                  placeholder="Standard morning shift instructions"
                />
              </div>

              <div className="actions-row">
                <button type="button" className="btn" onClick={() => setStep(3)}>
                  Back
                </button>
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={() => handleNextFromStep(4)}
                >
                  Next: Review & Confirm
                </button>
              </div>
            </div>
          )}

          {step === 5 && (
            <div className="form-grid">
              <h3 className="panel-title">Step 5: Review & Confirm Atomic Assignment</h3>
              <div className="table-wrap">
                <table>
                  <tbody>
                    <tr>
                      <th>Batch</th>
                      <td>
                        {selectedBatch
                          ? `${selectedBatch.config_name} v${selectedBatch.config_version} (seed ${selectedBatch.seed})`
                          : selectedBatchId}
                      </td>
                    </tr>
                    <tr>
                      <th>Papers Selected</th>
                      <td className="mono">{selectedPaperIds.length} paper(s)</td>
                    </tr>
                    <tr>
                      <th>Target Centre</th>
                      <td>
                        {selectedCentre
                          ? `${selectedCentre.centre_code} — ${selectedCentre.name} (${selectedCentre.city})`
                          : selectedCentreId}
                      </td>
                    </tr>
                    <tr>
                      <th>Exam Session</th>
                      <td>
                        {sessionMode === "existing" && selectedExistingSession
                          ? `${selectedExistingSession.title} (${selectedExistingSession.exam_date})`
                          : `${title.trim()} (${examDate}, ${timezoneName}, ${durationMinutes} min)`}
                      </td>
                    </tr>
                    <tr>
                      <th>UTC Window</th>
                      <td className="mono">
                        {sessionMode === "existing" && selectedExistingSession
                          ? `${selectedExistingSession.start_utc} → ${selectedExistingSession.end_utc}`
                          : `${startUtcIso} → ${endUtcIso}`}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>

              <div className="actions-row">
                <button type="button" className="btn" onClick={() => setStep(4)}>
                  Back
                </button>
                <button
                  type="button"
                  className="btn btn-success"
                  disabled={busy}
                  onClick={() => void handleConfirmSubmit()}
                >
                  {busy ? "Creating..." : "Confirm & Create Assignments"}
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
