import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  ApiError,
  contributeKeyShare,
  createExamCentre,
  fetchDistributions,
  fetchExamCentres,
  fetchKeyCustodianRoster,
  fetchKeyReleaseSessions,
  fetchPapers,
  openKeyReleaseSession,
  reconstructAndRelease,
  sealPaperForCentre,
  updateExamCentre,
} from "../api/client";
import type {
  ExamCentre,
  KeyCustodianRoster,
  KeyReleaseSession,
  PaperDistribution,
  PaperSummary,
} from "../api/types";

export function CentresReleasePage() {
  const [centres, setCentres] = useState<ExamCentre[]>([]);
  const [papers, setPapers] = useState<PaperSummary[]>([]);
  const [distributions, setDistributions] = useState<PaperDistribution[]>([]);
  const [roster, setRoster] = useState<KeyCustodianRoster | null>(null);
  const [sessions, setSessions] = useState<KeyReleaseSession[]>([]);

  const [centreCode, setCentreCode] = useState("");
  const [centreName, setCentreName] = useState("");
  const [centreLocation, setCentreLocation] = useState("");

  const [sealPaperId, setSealPaperId] = useState("");
  const [sealCentreCode, setSealCentreCode] = useState("");

  const [shareInputs, setShareInputs] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [cList, pList, dList, kRoster, kSessions] = await Promise.all([
        fetchExamCentres(),
        fetchPapers(),
        fetchDistributions(),
        fetchKeyCustodianRoster(),
        fetchKeyReleaseSessions(),
      ]);
      setCentres(cList);
      setPapers(pList);
      setDistributions(dList);
      setRoster(kRoster);
      setSessions(kSessions);
      if (pList.length > 0 && !sealPaperId) {
        setSealPaperId(String(pList[0].id));
      }
      const activeCentres = cList.filter((c) => c.is_active);
      if (activeCentres.length > 0 && !sealCentreCode) {
        setSealCentreCode(activeCentres[0].code);
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load release console");
    } finally {
      setLoading(false);
    }
  }, [sealCentreCode, sealPaperId]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleCreateCentre = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const created = await createExamCentre({
        code: centreCode,
        name: centreName,
        location: centreLocation,
      });
      setCentreCode("");
      setCentreName("");
      setCentreLocation("");
      setNotice(`Exam centre "${created.code}" registered.`);
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to register centre");
    } finally {
      setBusy(false);
    }
  };

  const handleToggleCentre = async (centre: ExamCentre) => {
    setError(null);
    setNotice(null);
    try {
      await updateExamCentre(centre.code, { is_active: !centre.is_active });
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update centre");
    }
  };

  const handleSealPaper = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const dist = await sealPaperForCentre(Number(sealPaperId), sealCentreCode);
      setNotice(
        `Paper #${dist.paper_id} sealed for centre ${dist.centre_code} with AES-256-GCM.`
      );
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to seal paper");
    } finally {
      setBusy(false);
    }
  };

  const handleOpenSession = async (distributionUid: string) => {
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      await openKeyReleaseSession(distributionUid);
      setNotice("3-of-5 Shamir key authorization session opened.");
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to open release session");
    } finally {
      setBusy(false);
    }
  };

  const handleContributeShare = async (sessionUid: string) => {
    const shareValue = (shareInputs[sessionUid] ?? "").trim();
    if (!shareValue) return;
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const updated = await contributeKeyShare(sessionUid, shareValue);
      setShareInputs((prev) => ({ ...prev, [sessionUid]: "" }));
      setNotice(
        `Your custodian share was verified (${updated.shares_collected}/${updated.total_custodians} collected).`
      );
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Share verification failed");
    } finally {
      setBusy(false);
    }
  };

  const handleReconstructRelease = async (sessionUid: string) => {
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const res = await reconstructAndRelease(sessionUid);
      setNotice(
        `Master key reconstructed from 3-of-5 shares. Paper #${res.paper_id} released to ${res.centre_code}.`
      );
      await loadAll();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Reconstruction failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <h2 className="page-title">Centres, Distribution & Shamir Key Release</h2>
          <p className="page-subtitle">
            Manage examination centres, encrypt packages with AES-256-GCM, and authorize release via 3-of-5 Shamir Secret Sharing.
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

      {/* Ordinary Administration: Centres & Sealed Packaging */}
      <div className="panel">
        <div className="panel-header">
          <h3 className="panel-title">Examination Centres</h3>
        </div>
        <form className="filter-bar" onSubmit={(e) => void handleCreateCentre(e)}>
          <div className="field">
            <label htmlFor="centre_code">Centre Code</label>
            <input
              id="centre_code"
              className="input"
              value={centreCode}
              onChange={(e) => setCentreCode(e.target.value)}
              placeholder="CTR-EAST"
              required
            />
          </div>
          <div className="field">
            <label htmlFor="centre_name">Centre Name</label>
            <input
              id="centre_name"
              className="input"
              value={centreName}
              onChange={(e) => setCentreName(e.target.value)}
              placeholder="East Zone Exam Centre"
              required
            />
          </div>
          <div className="field">
            <label htmlFor="centre_location">Location</label>
            <input
              id="centre_location"
              className="input"
              value={centreLocation}
              onChange={(e) => setCentreLocation(e.target.value)}
              placeholder="Bengaluru East"
              required
            />
          </div>
          <button type="submit" className="btn btn-primary" disabled={busy}>
            Add Centre
          </button>
        </form>

        {!loading && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Code</th>
                  <th>Name</th>
                  <th>Location</th>
                  <th>Status</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {centres.map((c) => (
                  <tr key={c.code}>
                    <td className="mono">{c.code}</td>
                    <td>{c.name}</td>
                    <td>{c.location}</td>
                    <td>
                      <span className={c.is_active ? "badge badge-approved" : "badge badge-rejected"}>
                        {c.is_active ? "ACTIVE" : "INACTIVE"}
                      </span>
                    </td>
                    <td>
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => void handleToggleCentre(c)}
                      >
                        {c.is_active ? "Deactivate" : "Activate"}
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
          <h3 className="panel-title">Encrypt & Seal Paper for Centre</h3>
        </div>
        {papers.length === 0 ? (
          <p>Generate an examination paper first before sealing a distribution package.</p>
        ) : (
          <form className="filter-bar" onSubmit={(e) => void handleSealPaper(e)}>
            <div className="field">
              <label htmlFor="seal_paper_id">Examination Paper</label>
              <select
                id="seal_paper_id"
                className="select"
                value={sealPaperId}
                onChange={(e) => setSealPaperId(e.target.value)}
              >
                {papers.map((p) => (
                  <option key={p.id} value={p.id}>
                    Paper #{p.id} (seed {p.random_seed})
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="seal_centre_code">Target Exam Centre</label>
              <select
                id="seal_centre_code"
                className="select"
                value={sealCentreCode}
                onChange={(e) => setSealCentreCode(e.target.value)}
              >
                {centres
                  .filter((c) => c.is_active)
                  .map((c) => (
                    <option key={c.code} value={c.code}>
                      {c.code} — {c.name}
                    </option>
                  ))}
              </select>
            </div>
            <button type="submit" className="btn btn-primary" disabled={busy}>
              Seal Encrypted Package
            </button>
          </form>
        )}

        {distributions.length > 0 && (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Paper</th>
                  <th>Centre</th>
                  <th>Centre Watermark (SHA-256)</th>
                  <th>Status</th>
                  <th>Authorization</th>
                </tr>
              </thead>
              <tbody>
                {distributions.map((d) => (
                  <tr key={d.distribution_uid}>
                    <td className="mono">Paper #{d.paper_id}</td>
                    <td className="mono">{d.centre_code}</td>
                    <td className="mono">{d.watermark_sha256.slice(0, 24)}...</td>
                    <td>
                      <span
                        className={
                          d.status === "RELEASED" ? "badge badge-approved" : "badge badge-pending"
                        }
                      >
                        {d.status}
                      </span>
                    </td>
                    <td>
                      {d.status === "SEALED" && !d.active_session_uid ? (
                        <button
                          type="button"
                          className="btn btn-sm btn-primary"
                          disabled={busy}
                          onClick={() => void handleOpenSession(d.distribution_uid)}
                        >
                          Initiate 3-of-5 Release
                        </button>
                      ) : d.status === "RELEASED" ? (
                        <span className="badge badge-approved">
                          Released by {d.released_by_username}
                        </span>
                      ) : (
                        <span className="badge badge-neutral">
                          Session Open ({d.shares_collected}/{d.total_custodians})
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Visually Separated Sensitive Key Authorization Zone */}
      <div className="panel security-zone">
        <div className="panel-header">
          <div>
            <h3 className="panel-title">
              Sensitive Cryptographic Key Authorization (Shamir 3-of-5)
            </h3>
            <p className="page-subtitle">
              Each authorized Admin custodian must sign in with their own account and submit their independent share.
            </p>
          </div>
          <span className={roster?.initialized ? "badge badge-approved" : "badge badge-rejected"}>
            {roster?.initialized ? "MASTER KEY CEREMONY ACTIVE" : "NOT INITIALIZED"}
          </span>
        </div>

        <p>
          <strong>Authorized Key Custodians:</strong>{" "}
          {roster?.custodians.map((c) => c.username).join(", ") || "None"}
        </p>

        {sessions.length === 0 ? (
          <p>No key release sessions initiated. Seal a paper above and initiate 3-of-5 release.</p>
        ) : (
          <div className="form-grid">
            {sessions.map((s) => (
              <div
                key={s.session_uid}
                className="panel"
                style={{ marginBottom: 0, backgroundColor: "var(--bg-elevated)" }}
              >
                <div className="panel-header">
                  <div>
                    <strong>
                      Paper #{s.paper_id} → Centre {s.centre_code}
                    </strong>{" "}
                    <span className="badge badge-neutral">{s.status}</span>
                  </div>
                  <div>
                    <span
                      className={
                        s.threshold_reached ? "badge badge-approved" : "badge badge-pending"
                      }
                    >
                      {s.shares_collected} / {s.total_custodians} Shares Collected{" "}
                      {s.threshold_reached ? "(3-of-5 Threshold Reached)" : "(Need 3)"}
                    </span>
                  </div>
                </div>

                <p>
                  <strong>Verified Custodians Contributed:</strong>{" "}
                  {s.contributed_by.length > 0 ? s.contributed_by.join(", ") : "None yet"}
                </p>

                {s.status !== "RELEASED" && (
                  <div className="form-grid">
                    {s.current_user_is_custodian && !s.current_user_has_contributed && (
                      <div className="actions-row">
                        <input
                          type="password"
                          className="input"
                          style={{ flex: 1 }}
                          aria-label={`Shamir share for ${s.centre_code}`}
                          placeholder="Paste your custodian Shamir share (SSS1:...)"
                          value={shareInputs[s.session_uid] ?? ""}
                          onChange={(e) =>
                            setShareInputs((prev) => ({
                              ...prev,
                              [s.session_uid]: e.target.value,
                            }))
                          }
                        />
                        <button
                          type="button"
                          className="btn btn-primary"
                          disabled={busy || !(shareInputs[s.session_uid] ?? "").trim()}
                          onClick={() => void handleContributeShare(s.session_uid)}
                        >
                          Submit My Share
                        </button>
                      </div>
                    )}

                    {s.current_user_has_contributed && (
                      <span className="badge badge-approved">
                        Your custodian share is verified for this session
                      </span>
                    )}

                    <div>
                      <button
                        type="button"
                        className="btn btn-success"
                        disabled={busy || !s.threshold_reached}
                        onClick={() => void handleReconstructRelease(s.session_uid)}
                      >
                        Reconstruct Master Key & Release Paper
                      </button>
                    </div>
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
