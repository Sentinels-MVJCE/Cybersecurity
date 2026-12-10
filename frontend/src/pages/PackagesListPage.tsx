import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  ApiError,
  fetchAssignments,
  fetchExamCentres,
  fetchPackages,
  generateExamPackage,
} from "../api/client";
import type {
  AssignmentSummary,
  ExamCentre,
  ExamPackageSummary,
  PackageStatus,
} from "../api/types";
import { PackageStatusBadge, ReadinessStatusBadge } from "../components/StatusBadge";

const PACKAGE_STATUSES: PackageStatus[] = [
  "GENERATING",
  "GENERATED",
  "ACTIVE",
  "FAILED",
  "SUPERSEDED",
  "REVOKED",
];

export function PackagesListPage() {
  const navigate = useNavigate();

  const [packages, setPackages] = useState<ExamPackageSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);

  const [assignments, setAssignments] = useState<AssignmentSummary[]>([]);
  const [centres, setCentres] = useState<ExamCentre[]>([]);

  const [selectedAssignmentId, setSelectedAssignmentId] = useState("");
  const [forceRegenerate, setForceRegenerate] = useState(false);
  const [regenerateReason, setRegenerateReason] = useState("");

  const [centreFilter, setCentreFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState<PackageStatus | "">("");
  const [currentOnly, setCurrentOnly] = useState(false);

  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    void (async () => {
      try {
        const [aRes, cRes] = await Promise.all([
          fetchAssignments({ page: 1, pageSize: 100 }),
          fetchExamCentres({ page: 1, pageSize: 100 }),
        ]);
        const eligibleAssignments = aRes.items.filter(
          (a) => a.status === "DRAFT" || a.status === "SCHEDULED" || a.status === "ACTIVE"
        );
        setAssignments(eligibleAssignments);
        setCentres(cRes.items);
        if (eligibleAssignments.length > 0) {
          setSelectedAssignmentId(eligibleAssignments[0].public_id);
        }
      } catch {
        // Handled cleanly by main list state
      }
    })();
  }, []);

  const loadPackages = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetchPackages({
        centrePublicId: centreFilter || undefined,
        status: statusFilter || undefined,
        currentOnly,
        page,
        pageSize: 15,
      });
      setPackages(res.items);
      setTotal(res.total);
      setTotalPages(res.total_pages);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load exam packages");
    } finally {
      setLoading(false);
    }
  }, [centreFilter, currentOnly, page, statusFilter]);

  useEffect(() => {
    void loadPackages();
  }, [loadPackages]);

  const handleGenerate = async (e: FormEvent) => {
    e.preventDefault();
    if (!selectedAssignmentId) {
      setError("Select an assignment first.");
      return;
    }
    if (forceRegenerate && regenerateReason.trim().length < 3) {
      setError("Provide a reason (>= 3 characters) when forcing regeneration.");
      return;
    }
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      const created = await generateExamPackage({
        assignment_public_id: selectedAssignmentId,
        force_regenerate: forceRegenerate,
        ...(forceRegenerate ? { regenerate_reason: regenerateReason.trim() } : {}),
      });
      setNotice(
        created.reused_existing
          ? `Reused existing v${created.version} package for ${created.centre_code}.`
          : `Generated & signed SEP3B v${created.version} package for ${created.centre_code}.`
      );
      setForceRegenerate(false);
      setRegenerateReason("");
      await loadPackages();
      navigate(`/admin/packages/${created.public_id}`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to generate package");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <h2 className="page-title">Encrypted Exam Packages (SEP3B)</h2>
          <p className="page-subtitle">
            Generate AES-256-GCM + Ed25519 packages, manage centre downloads, verify integrity, and evaluate offline readiness.
          </p>
        </div>
        <Link to="/admin/assignments" className="btn">
          View Assignments
        </Link>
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
          <h3 className="panel-title">Generate Encrypted Package for Assignment</h3>
        </div>
        {assignments.length === 0 ? (
          <p>
            No active or scheduled centre assignments available.{" "}
            <Link to="/admin/assignments/new">Create an assignment first.</Link>
          </p>
        ) : (
          <form className="form-grid" onSubmit={(e) => void handleGenerate(e)}>
            <div className="field">
              <label htmlFor="pkg_assignment_select">Target Centre Assignment</label>
              <select
                id="pkg_assignment_select"
                className="select"
                value={selectedAssignmentId}
                onChange={(e) => setSelectedAssignmentId(e.target.value)}
              >
                {assignments.map((a) => (
                  <option key={a.public_id} value={a.public_id}>
                    {a.exam_session.title} ({a.exam_session.exam_date}) — {a.centre.centre_code} (
                    {a.centre.name}) — Paper #{a.paper_index ?? "?"} [{a.status}]
                  </option>
                ))}
              </select>
            </div>

            <div className="actions-row">
              <label className="actions-row" style={{ cursor: "pointer" }}>
                <input
                  type="checkbox"
                  checked={forceRegenerate}
                  onChange={(e) => setForceRegenerate(e.target.checked)}
                />
                <span>Force Regenerate & Supersede Existing Version</span>
              </label>
            </div>

            {forceRegenerate && (
              <div className="field">
                <label htmlFor="pkg_regen_reason">Supersession Reason (required)</label>
                <input
                  id="pkg_regen_reason"
                  className="input"
                  value={regenerateReason}
                  onChange={(e) => setRegenerateReason(e.target.value)}
                  placeholder="Policy or signing rotation update"
                />
              </div>
            )}

            <div>
              <button type="submit" className="btn btn-primary" disabled={busy}>
                {busy ? "Generating Package..." : "Generate Encrypted Package"}
              </button>
            </div>
          </form>
        )}
      </div>

      <div className="panel">
        <div className="filter-bar">
          <div className="field">
            <label htmlFor="pkg_centre_filter">Centre</label>
            <select
              id="pkg_centre_filter"
              className="select"
              value={centreFilter}
              onChange={(e) => {
                setCentreFilter(e.target.value);
                setPage(1);
              }}
            >
              <option value="">All Centres</option>
              {centres.map((c) => (
                <option key={c.public_id} value={c.public_id}>
                  {c.centre_code} — {c.name}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="pkg_status_filter">Package Status</label>
            <select
              id="pkg_status_filter"
              className="select"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value as PackageStatus | "");
                setPage(1);
              }}
            >
              <option value="">All Statuses</option>
              {PACKAGE_STATUSES.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </div>
          <label className="actions-row" style={{ cursor: "pointer", paddingBottom: 8 }}>
            <input
              type="checkbox"
              checked={currentOnly}
              onChange={(e) => {
                setCurrentOnly(e.target.checked);
                setPage(1);
              }}
            />
            <span>Current Versions Only</span>
          </label>
        </div>

        {loading ? (
          <p>Loading encrypted packages...</p>
        ) : packages.length === 0 ? (
          <p>No encrypted packages found for the current filters.</p>
        ) : (
          <>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Exam & Centre</th>
                    <th>Version</th>
                    <th>Status</th>
                    <th>Download</th>
                    <th>Verification</th>
                    <th>Offline Readiness</th>
                    <th>Manifest Hash</th>
                    <th>Action</th>
                  </tr>
                </thead>
                <tbody>
                  {packages.map((p) => (
                    <tr key={p.public_id}>
                      <td>
                        <div>
                          <strong>{p.session_title}</strong> ({p.exam_date})
                        </div>
                        <div style={{ color: "var(--text-secondary)", fontSize: 12 }}>
                          {p.centre_code} — {p.centre_name} • Paper #{p.paper_index ?? "?"}
                        </div>
                      </td>
                      <td className="mono">
                        v{p.version} {p.is_current ? "(CURRENT)" : ""}
                      </td>
                      <td>
                        <PackageStatusBadge status={p.status} />
                      </td>
                      <td className="mono">{p.latest_download_status ?? "NOT STARTED"}</td>
                      <td>
                        {p.latest_verification_status ? (
                          <span
                            className={
                              p.latest_verification_status === "PASS"
                                ? "badge badge-approved"
                                : "badge badge-rejected"
                            }
                          >
                            {p.latest_verification_status}
                          </span>
                        ) : (
                          <span className="badge badge-neutral">UNVERIFIED</span>
                        )}
                      </td>
                      <td>
                        {p.latest_readiness_status ? (
                          <ReadinessStatusBadge
                            status={p.latest_readiness_status}
                            valid={p.latest_readiness_valid ?? true}
                          />
                        ) : (
                          <span className="badge badge-neutral">NOT CHECKED</span>
                        )}
                      </td>
                      <td className="mono">
                        {p.manifest_sha256_prefix ? `${p.manifest_sha256_prefix}...` : "—"}
                      </td>
                      <td>
                        <Link to={`/admin/packages/${p.public_id}`} className="btn btn-sm">
                          Inspect / Manage
                        </Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="pagination">
              <span>
                Showing page {page} of {totalPages} ({total} packages)
              </span>
              <div className="actions-row">
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={page <= 1}
                  onClick={() => setPage((x) => x - 1)}
                >
                  Previous
                </button>
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={page >= totalPages}
                  onClick={() => setPage((x) => x + 1)}
                >
                  Next
                </button>
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
