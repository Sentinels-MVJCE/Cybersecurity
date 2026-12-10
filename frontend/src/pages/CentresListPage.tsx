import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import {
  activateExamCentre,
  ApiError,
  createExamCentre,
  deactivateExamCentre,
  fetchExamCentres,
} from "../api/client";
import type { ExamCentre } from "../api/types";
import { validateCentreForm, type CentreFormValues } from "../utils/phase3Validation";

const INITIAL_FORM: CentreFormValues = {
  centre_code: "",
  name: "",
  address: "",
  city: "",
  state: "",
  country: "India",
  postal_code: "",
  contact_person: "",
  contact_email: "",
  contact_phone: "",
};

export function CentresListPage() {
  const [centres, setCentres] = useState<ExamCentre[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);

  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<"" | "active" | "inactive">("");
  const [stateFilter, setStateFilter] = useState("");
  const [countryFilter, setCountryFilter] = useState("");
  const [sortBy, setSortBy] = useState("centre_code");
  const [sortDir, setSortDir] = useState<"asc" | "desc">("asc");

  const [showCreateForm, setShowCreateForm] = useState(false);
  const [formValues, setFormValues] = useState<CentreFormValues>(INITIAL_FORM);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});

  const [deactivateTarget, setDeactivateTarget] = useState<ExamCentre | null>(null);
  const [deactivateReason, setDeactivateReason] = useState("");
  const [confirmRevoke, setConfirmRevoke] = useState(false);

  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const loadCentres = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetchExamCentres({
        search: search.trim() || undefined,
        isActive:
          statusFilter === "active"
            ? true
            : statusFilter === "inactive"
              ? false
              : undefined,
        state: stateFilter.trim() || undefined,
        country: countryFilter.trim() || undefined,
        sortBy,
        sortDir,
        page,
        pageSize: 15,
      });
      setCentres(res.items);
      setTotal(res.total);
      setTotalPages(res.total_pages);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load exam centres");
    } finally {
      setLoading(false);
    }
  }, [countryFilter, page, search, sortBy, sortDir, stateFilter, statusFilter]);

  useEffect(() => {
    void loadCentres();
  }, [loadCentres]);

  const handleCreateSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setNotice(null);
    const localErrors = validateCentreForm(formValues, { requireCode: true });
    setFieldErrors(localErrors);
    if (Object.keys(localErrors).length > 0) {
      return;
    }

    setBusy(true);
    try {
      const created = await createExamCentre({
        ...formValues,
        centre_code: formValues.centre_code.trim().toUpperCase(),
        contact_phone: formValues.contact_phone.trim().replace(/[\s()-]/g, ""),
      });
      setFormValues(INITIAL_FORM);
      setFieldErrors({});
      setShowCreateForm(false);
      setNotice(`Exam centre "${created.centre_code}" created successfully.`);
      setPage(1);
      await loadCentres();
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
        if (Object.keys(err.fieldErrors).length > 0) {
          setFieldErrors(err.fieldErrors);
        }
      } else {
        setError("Failed to create exam centre");
      }
    } finally {
      setBusy(false);
    }
  };

  const handleActivate = async (centre: ExamCentre) => {
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      await activateExamCentre(centre.public_id);
      setNotice(`Exam centre "${centre.centre_code}" reactivated.`);
      await loadCentres();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to activate centre");
    } finally {
      setBusy(false);
    }
  };

  const openDeactivateDialog = (centre: ExamCentre) => {
    setError(null);
    setNotice(null);
    setDeactivateTarget(centre);
    setDeactivateReason("");
    setConfirmRevoke(false);
  };

  const handleConfirmDeactivate = async (e: FormEvent) => {
    e.preventDefault();
    if (!deactivateTarget) return;
    setError(null);
    setNotice(null);
    setBusy(true);
    try {
      await deactivateExamCentre(deactivateTarget.public_id, {
        confirm_revoke: confirmRevoke,
        reason: deactivateReason.trim() || undefined,
      });
      const code = deactivateTarget.centre_code;
      setDeactivateTarget(null);
      setNotice(
        confirmRevoke && deactivateTarget.active_assignment_count > 0
          ? `Centre "${code}" deactivated and ${deactivateTarget.active_assignment_count} live assignment(s) revoked.`
          : `Centre "${code}" deactivated.`
      );
      await loadCentres();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to deactivate centre");
    } finally {
      setBusy(false);
    }
  };

  const setField = (key: keyof CentreFormValues, value: string) => {
    setFormValues((prev) => ({ ...prev, [key]: value }));
  };

  return (
    <div>
      <div className="page-header">
        <div>
          <h2 className="page-title">Examination Centres</h2>
          <p className="page-subtitle">
            Register, update, search, and govern activation status for examination centres.
          </p>
        </div>
        <button
          type="button"
          className="btn btn-primary"
          onClick={() => setShowCreateForm((v) => !v)}
        >
          {showCreateForm ? "Hide Create Form" : "+ Register Exam Centre"}
        </button>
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

      {showCreateForm && (
        <div className="panel">
          <div className="panel-header">
            <h3 className="panel-title">Register New Examination Centre</h3>
          </div>
          <form className="form-grid" onSubmit={(e) => void handleCreateSubmit(e)} noValidate>
            <div className="form-row-2">
              <div className="field">
                <label htmlFor="create_centre_code">Centre Code (immutable)</label>
                <input
                  id="create_centre_code"
                  className="input"
                  value={formValues.centre_code}
                  onChange={(e) => setField("centre_code", e.target.value)}
                  placeholder="CTR-DELHI-01"
                />
                {fieldErrors.centre_code && (
                  <span className="field-error">{fieldErrors.centre_code}</span>
                )}
              </div>
              <div className="field">
                <label htmlFor="create_centre_name">Centre Name</label>
                <input
                  id="create_centre_name"
                  className="input"
                  value={formValues.name}
                  onChange={(e) => setField("name", e.target.value)}
                  placeholder="New Delhi Central Testing Hub"
                />
                {fieldErrors.name && (
                  <span className="field-error">{fieldErrors.name}</span>
                )}
              </div>
            </div>

            <div className="field">
              <label htmlFor="create_centre_address">Street Address</label>
              <input
                id="create_centre_address"
                className="input"
                value={formValues.address}
                onChange={(e) => setField("address", e.target.value)}
                placeholder="14 Institutional Area, Sector 5"
              />
              {fieldErrors.address && (
                <span className="field-error">{fieldErrors.address}</span>
              )}
            </div>

            <div className="form-row-2">
              <div className="field">
                <label htmlFor="create_centre_city">City</label>
                <input
                  id="create_centre_city"
                  className="input"
                  value={formValues.city}
                  onChange={(e) => setField("city", e.target.value)}
                  placeholder="New Delhi"
                />
                {fieldErrors.city && (
                  <span className="field-error">{fieldErrors.city}</span>
                )}
              </div>
              <div className="field">
                <label htmlFor="create_centre_state">State / Province</label>
                <input
                  id="create_centre_state"
                  className="input"
                  value={formValues.state}
                  onChange={(e) => setField("state", e.target.value)}
                  placeholder="Delhi"
                />
                {fieldErrors.state && (
                  <span className="field-error">{fieldErrors.state}</span>
                )}
              </div>
            </div>

            <div className="form-row-2">
              <div className="field">
                <label htmlFor="create_centre_country">Country</label>
                <input
                  id="create_centre_country"
                  className="input"
                  value={formValues.country}
                  onChange={(e) => setField("country", e.target.value)}
                  placeholder="India"
                />
                {fieldErrors.country && (
                  <span className="field-error">{fieldErrors.country}</span>
                )}
              </div>
              <div className="field">
                <label htmlFor="create_centre_postal">Postal Code</label>
                <input
                  id="create_centre_postal"
                  className="input"
                  value={formValues.postal_code}
                  onChange={(e) => setField("postal_code", e.target.value)}
                  placeholder="110001"
                />
                {fieldErrors.postal_code && (
                  <span className="field-error">{fieldErrors.postal_code}</span>
                )}
              </div>
            </div>

            <div className="form-row-2">
              <div className="field">
                <label htmlFor="create_contact_person">Contact Person</label>
                <input
                  id="create_contact_person"
                  className="input"
                  value={formValues.contact_person}
                  onChange={(e) => setField("contact_person", e.target.value)}
                  placeholder="Dr. Ananya Rao"
                />
                {fieldErrors.contact_person && (
                  <span className="field-error">{fieldErrors.contact_person}</span>
                )}
              </div>
              <div className="field">
                <label htmlFor="create_contact_email">Contact Email</label>
                <input
                  id="create_contact_email"
                  type="email"
                  className="input"
                  value={formValues.contact_email}
                  onChange={(e) => setField("contact_email", e.target.value)}
                  placeholder="coordinator@centre.example"
                />
                {fieldErrors.contact_email && (
                  <span className="field-error">{fieldErrors.contact_email}</span>
                )}
              </div>
            </div>

            <div className="field">
              <label htmlFor="create_contact_phone">
                Contact Phone (International E.164, e.g. +919876543210)
              </label>
              <input
                id="create_contact_phone"
                className="input"
                value={formValues.contact_phone}
                onChange={(e) => setField("contact_phone", e.target.value)}
                placeholder="+919876543210"
              />
              {fieldErrors.contact_phone && (
                <span className="field-error">{fieldErrors.contact_phone}</span>
              )}
            </div>

            <div className="actions-row">
              <button type="submit" className="btn btn-primary" disabled={busy}>
                {busy ? "Saving..." : "Create Exam Centre"}
              </button>
              <button
                type="button"
                className="btn"
                onClick={() => {
                  setShowCreateForm(false);
                  setFieldErrors({});
                }}
              >
                Cancel
              </button>
            </div>
          </form>
        </div>
      )}

      {deactivateTarget && (
        <div className="panel security-zone" role="dialog" aria-modal="true" aria-label="Confirm Centre Deactivation">
          <div className="panel-header">
            <h3 className="panel-title">
              Deactivate Centre {deactivateTarget.centre_code}
            </h3>
          </div>
          {deactivateTarget.active_assignment_count > 0 ? (
            <div className="alert alert-error">
              This centre currently has{" "}
              <strong>{deactivateTarget.active_assignment_count}</strong> non-terminal
              assignment(s) (DRAFT, SCHEDULED, or ACTIVE). Deactivation requires
              confirming revocation of those assignments.
            </div>
          ) : (
            <p>
              Confirm deactivating <strong>{deactivateTarget.name}</strong> (
              {deactivateTarget.centre_code}). No active assignments are impacted.
            </p>
          )}
          <form className="form-grid" onSubmit={(e) => void handleConfirmDeactivate(e)}>
            {deactivateTarget.active_assignment_count > 0 && (
              <>
                <label className="actions-row" style={{ cursor: "pointer" }}>
                  <input
                    type="checkbox"
                    checked={confirmRevoke}
                    onChange={(e) => setConfirmRevoke(e.target.checked)}
                  />
                  <span>
                    Confirm atomic revocation of all{" "}
                    {deactivateTarget.active_assignment_count} impacted assignment(s)
                  </span>
                </label>
                <div className="field">
                  <label htmlFor="deactivate_reason">
                    Revocation Reason (optional override)
                  </label>
                  <input
                    id="deactivate_reason"
                    className="input"
                    value={deactivateReason}
                    onChange={(e) => setDeactivateReason(e.target.value)}
                    placeholder="Centre maintenance / security hold"
                  />
                </div>
              </>
            )}
            <div className="actions-row">
              <button
                type="submit"
                className="btn btn-danger"
                disabled={
                  busy ||
                  (deactivateTarget.active_assignment_count > 0 && !confirmRevoke)
                }
              >
                {busy ? "Deactivating..." : "Confirm Deactivate"}
              </button>
              <button
                type="button"
                className="btn"
                onClick={() => setDeactivateTarget(null)}
              >
                Cancel
              </button>
            </div>
          </form>
        </div>
      )}

      <div className="panel">
        <div className="filter-bar">
          <div className="field">
            <label htmlFor="centre_search">Search (Code, Name, City)</label>
            <input
              id="centre_search"
              className="input"
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
              placeholder="CTR-NORTH or Bengaluru..."
            />
          </div>
          <div className="field">
            <label htmlFor="centre_status_filter">Status</label>
            <select
              id="centre_status_filter"
              className="select"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value as "" | "active" | "inactive");
                setPage(1);
              }}
            >
              <option value="">All</option>
              <option value="active">Active Only</option>
              <option value="inactive">Inactive Only</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="centre_state_filter">State</label>
            <input
              id="centre_state_filter"
              className="input"
              value={stateFilter}
              onChange={(e) => {
                setStateFilter(e.target.value);
                setPage(1);
              }}
              placeholder="Karnataka"
            />
          </div>
          <div className="field">
            <label htmlFor="centre_country_filter">Country</label>
            <input
              id="centre_country_filter"
              className="input"
              value={countryFilter}
              onChange={(e) => {
                setCountryFilter(e.target.value);
                setPage(1);
              }}
              placeholder="India"
            />
          </div>
          <div className="field">
            <label htmlFor="centre_sort_by">Sort By</label>
            <select
              id="centre_sort_by"
              className="select"
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value)}
            >
              <option value="centre_code">Centre Code</option>
              <option value="name">Name</option>
              <option value="city">City</option>
              <option value="state">State</option>
              <option value="created_at">Created</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="centre_sort_dir">Order</label>
            <select
              id="centre_sort_dir"
              className="select"
              value={sortDir}
              onChange={(e) => setSortDir(e.target.value as "asc" | "desc")}
            >
              <option value="asc">Ascending</option>
              <option value="desc">Descending</option>
            </select>
          </div>
        </div>

        {loading ? (
          <p>Loading examination centres...</p>
        ) : centres.length === 0 ? (
          <p>No examination centres match the current filters.</p>
        ) : (
          <>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Code</th>
                    <th>Name</th>
                    <th>Location</th>
                    <th>Contact</th>
                    <th>Live Assignments</th>
                    <th>Status</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {centres.map((c) => (
                    <tr key={c.public_id}>
                      <td className="mono">{c.centre_code}</td>
                      <td>
                        <Link to={`/admin/centres/${c.public_id}`}>{c.name}</Link>
                      </td>
                      <td>
                        {c.city}, {c.state}, {c.country}
                      </td>
                      <td>
                        <div>{c.contact_person}</div>
                        <div className="mono">{c.contact_phone}</div>
                      </td>
                      <td className="mono">{c.active_assignment_count}</td>
                      <td>
                        <span
                          className={
                            c.is_active ? "badge badge-approved" : "badge badge-rejected"
                          }
                        >
                          {c.is_active ? "ACTIVE" : "INACTIVE"}
                        </span>
                      </td>
                      <td>
                        <div className="actions-row">
                          <Link
                            to={`/admin/centres/${c.public_id}`}
                            className="btn btn-sm"
                          >
                            View / Edit
                          </Link>
                          {c.is_active ? (
                            <button
                              type="button"
                              className="btn btn-sm btn-danger"
                              disabled={busy}
                              onClick={() => openDeactivateDialog(c)}
                            >
                              Deactivate
                            </button>
                          ) : (
                            <button
                              type="button"
                              className="btn btn-sm btn-success"
                              disabled={busy}
                              onClick={() => void handleActivate(c)}
                            >
                              Activate
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="pagination">
              <span>
                Showing page {page} of {totalPages} ({total} total centres)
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
