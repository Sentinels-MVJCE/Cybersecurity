import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  ApiError,
  fetchAssignments,
  fetchEligibleBatches,
  fetchExamCentres,
} from "../api/client";
import type {
  AssignmentStatus,
  AssignmentSummary,
  EligibleBatch,
  ExamCentre,
} from "../api/types";
import { AssignmentStatusBadge } from "../components/StatusBadge";
import { formatInTimezone } from "../utils/phase3Validation";

const ALL_STATUSES: AssignmentStatus[] = [
  "DRAFT",
  "SCHEDULED",
  "ACTIVE",
  "COMPLETED",
  "CANCELLED",
  "REVOKED",
];

export function AssignmentsListPage() {
  const [items, setItems] = useState<AssignmentSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);

  const [centres, setCentres] = useState<ExamCentre[]>([]);
  const [batches, setBatches] = useState<EligibleBatch[]>([]);

  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<AssignmentStatus | "">("");
  const [centreFilter, setCentreFilter] = useState("");
  const [batchFilter, setBatchFilter] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void (async () => {
      try {
        const [cRes, bRes] = await Promise.all([
          fetchExamCentres({ page: 1, pageSize: 100 }),
          fetchEligibleBatches(),
        ]);
        setCentres(cRes.items);
        setBatches(bRes);
      } catch {
        // Filter dropdown failure handled gracefully by list loader
      }
    })();
  }, []);

  const loadAssignments = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetchAssignments({
        search: search.trim() || undefined,
        status: statusFilter || undefined,
        centrePublicId: centreFilter || undefined,
        batchPublicId: batchFilter || undefined,
        dateFrom: dateFrom || undefined,
        dateTo: dateTo || undefined,
        page,
        pageSize: 15,
      });
      setItems(res.items);
      setTotal(res.total);
      setTotalPages(res.total_pages);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load assignments");
    } finally {
      setLoading(false);
    }
  }, [batchFilter, centreFilter, dateFrom, dateTo, page, search, statusFilter]);

  useEffect(() => {
    void loadAssignments();
  }, [loadAssignments]);

  return (
    <div>
      <div className="page-header">
        <div>
          <h2 className="page-title">Examination Assignments</h2>
          <p className="page-subtitle">
            Schedule examination sessions and bind generated papers to active exam centres.
          </p>
        </div>
        <Link to="/admin/assignments/new" className="btn btn-primary">
          + New Assignment Session
        </Link>
      </div>

      {error && (
        <div className="alert alert-error" role="alert">
          {error}
        </div>
      )}

      <div className="panel">
        <div className="filter-bar">
          <div className="field">
            <label htmlFor="assign_search">Search (Title, Centre, Paper)</label>
            <input
              id="assign_search"
              className="input"
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
              placeholder="Session title or CTR-..."
            />
          </div>
          <div className="field">
            <label htmlFor="assign_status_filter">Status</label>
            <select
              id="assign_status_filter"
              className="select"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value as AssignmentStatus | "");
                setPage(1);
              }}
            >
              <option value="">All Statuses</option>
              {ALL_STATUSES.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="assign_centre_filter">Centre</label>
            <select
              id="assign_centre_filter"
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
            <label htmlFor="assign_batch_filter">Batch</label>
            <select
              id="assign_batch_filter"
              className="select"
              value={batchFilter}
              onChange={(e) => {
                setBatchFilter(e.target.value);
                setPage(1);
              }}
            >
              <option value="">All Batches</option>
              {batches.map((b) => (
                <option key={b.public_id} value={b.public_id}>
                  {b.config_name} v{b.config_version} (seed {b.seed})
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="assign_date_from">Date From</label>
            <input
              id="assign_date_from"
              type="date"
              className="input"
              value={dateFrom}
              onChange={(e) => {
                setDateFrom(e.target.value);
                setPage(1);
              }}
            />
          </div>
          <div className="field">
            <label htmlFor="assign_date_to">Date To</label>
            <input
              id="assign_date_to"
              type="date"
              className="input"
              value={dateTo}
              onChange={(e) => {
                setDateTo(e.target.value);
                setPage(1);
              }}
            />
          </div>
        </div>

        {loading ? (
          <p>Loading assignments...</p>
        ) : items.length === 0 ? (
          <p>
            No centre exam assignments found. Create a new assignment session to bind papers
            to an active centre.
          </p>
        ) : (
          <>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Exam Session</th>
                    <th>Schedule (UTC / Local)</th>
                    <th>Centre</th>
                    <th>Paper</th>
                    <th>Content Hash Snapshot</th>
                    <th>Status</th>
                    <th>Action</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((a) => (
                    <tr key={a.public_id}>
                      <td>
                        <div>
                          <strong>{a.exam_session.title}</strong>
                        </div>
                        <div className="mono">{a.exam_session.exam_date}</div>
                      </td>
                      <td>
                        <div className="mono">{a.exam_session.start_utc}</div>
                        <div style={{ color: "var(--text-secondary)", fontSize: 12 }}>
                          {formatInTimezone(
                            a.exam_session.start_utc,
                            a.exam_session.timezone
                          )}{" "}
                          ({a.exam_session.duration_minutes} min)
                        </div>
                      </td>
                      <td>
                        <div className="mono">{a.centre.centre_code}</div>
                        <div>{a.centre.name}</div>
                      </td>
                      <td className="mono">
                        Paper #{a.paper_index ?? "?"} ({a.paper_public_id.slice(0, 8)})
                      </td>
                      <td className="mono">
                        {a.paper_content_hash_snapshot.slice(0, 16)}...
                      </td>
                      <td>
                        <AssignmentStatusBadge status={a.status} />
                      </td>
                      <td>
                        <Link
                          to={`/admin/assignments/${a.public_id}`}
                          className="btn btn-sm"
                        >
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
                Showing page {page} of {totalPages} ({total} total assignments)
              </span>
              <div className="actions-row">
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={page <= 1}
                  onClick={() => setPage((p) => p - 1)}
                >
                  Previous
                </button>
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={page >= totalPages}
                  onClick={() => setPage((p) => p + 1)}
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
