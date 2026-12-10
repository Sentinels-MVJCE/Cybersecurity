import { useCallback, useEffect, useState } from "react";
import { ApiError, fetchAuditLogs } from "../api/client";
import type { PaginatedAuditLogs } from "../api/types";

export function AuditLogsPage() {
  const [data, setData] = useState<PaginatedAuditLogs | null>(null);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadLogs = useCallback(async (targetPage: number) => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetchAuditLogs(targetPage, 25);
      setData(res);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load audit logs");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadLogs(page);
  }, [loadLogs, page]);

  return (
    <div>
      <div className="page-header">
        <div>
          <h2 className="page-title">Security Audit Logs</h2>
          <p className="page-subtitle">
            Hash-chained chronological record of question lifecycle, paper generation, and Shamir key release events.
          </p>
        </div>
        {data && (
          <span className={data.chain_valid ? "badge badge-approved" : "badge badge-rejected"}>
            {data.chain_valid ? "HASH CHAIN INTACT" : "HASH CHAIN TAMPERED"}
          </span>
        )}
      </div>

      {error && (
        <div className="alert alert-error" role="alert">
          {error}
        </div>
      )}

      <div className="panel">
        {loading ? (
          <p>Loading audit log chain...</p>
        ) : !data || data.items.length === 0 ? (
          <p>No audit log entries recorded yet.</p>
        ) : (
          <>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Timestamp (UTC)</th>
                    <th>Event Type</th>
                    <th>Actor</th>
                    <th>Target</th>
                    <th>Details</th>
                    <th>Event Hash</th>
                  </tr>
                </thead>
                <tbody>
                  {data.items.map((entry, idx) => (
                    <tr key={`${entry.event_hash}-${idx}`}>
                      <td className="mono">{entry.created_at}</td>
                      <td className="mono">{entry.event_type}</td>
                      <td>{entry.actor_username}</td>
                      <td className="mono">
                        {entry.target_type}:{entry.target_ref}
                      </td>
                      <td className="mono">{entry.details_json}</td>
                      <td className="mono">{entry.event_hash.slice(0, 16)}...</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="pagination">
              <span>
                Page {data.page} of {data.total_pages} ({data.total} events)
              </span>
              <div className="actions-row">
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={page <= 1}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                >
                  Previous
                </button>
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={page >= data.total_pages}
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
