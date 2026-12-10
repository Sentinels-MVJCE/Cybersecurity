import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AppRoutes } from "../App";
import { AuthProvider } from "../context/AuthContext";

function jsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderWithRouter(initialPath: string) {
  return render(
    <AuthProvider>
      <MemoryRouter initialEntries={[initialPath]}>
        <AppRoutes />
      </MemoryRouter>
    </AuthProvider>
  );
}

describe("Phase 3B Encrypted Packages UI", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("hides Encrypted Packages nav from SETTER", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url === "/api/me") {
          return jsonResponse({
            username: "setter1",
            role: "SETTER",
            is_active: true,
            created_at: "2026-12-10T10:00:00Z",
          });
        }
        if (url.startsWith("/api/questions/mine")) {
          return jsonResponse({ items: [], total: 0, page: 1, page_size: 20, total_pages: 1 });
        }
        return jsonResponse({}, 404);
      })
    );
    renderWithRouter("/setter");
    await screen.findByRole("heading", { name: /setter dashboard/i });
    expect(screen.queryByRole("link", { name: /encrypted packages/i })).not.toBeInTheDocument();
  });

  it("generates package, downloads to centre store, verifies, checks offline readiness, and revokes with reason", async () => {
    const user = userEvent.setup();
    let pkgStatus: "GENERATED" | "ACTIVE" | "REVOKED" = "GENERATED";
    let isCurrent = true;
    let downloaded = false;
    let verified = false;
    let readinessChecked = false;
    let revokeReason: string | null = null;

    const buildPkgDetail = () => ({
      public_id: "pkg-pub-1",
      assignment_public_id: "assign-pub-1",
      centre_public_id: "ctr-pub-1",
      centre_code: "CTR-NORTH",
      centre_name: "North Zone Hub",
      session_public_id: "sess-pub-1",
      session_title: "National Cyber Exam",
      exam_date: "2027-08-01",
      paper_public_id: "paper-pub-1",
      paper_index: 1,
      batch_public_id: "batch-pub-1",
      version: 1,
      is_current: isCurrent,
      status: pkgStatus,
      format_version: "1.0",
      size_bytes: 2048,
      chunk_size: 1024,
      file_sha256_prefix: "aaaaaaaaaaaaaaaa",
      content_sha256_prefix: "bbbbbbbbbbbbbbbb",
      manifest_sha256_prefix: "cccccccccccccccc",
      signing_key_id: "ed25519-key-2026-01",
      recipient_key_ref: "system-master-x25519-1234",
      latest_download_status: downloaded ? "COMPLETED" : null,
      latest_verification_status: verified ? "PASS" : null,
      latest_readiness_status: readinessChecked ? "READY_FOR_OFFLINE_EXAM" : null,
      latest_readiness_valid: readinessChecked ? !revokeReason : null,
      revoke_reason: revokeReason,
      revoked_by_username: revokeReason ? "admin" : null,
      revoked_at: revokeReason ? "2026-12-10T10:15:00Z" : null,
      created_by_username: "admin",
      created_at: "2026-12-10T10:00:00Z",
      updated_at: "2026-12-10T10:00:00Z",
      reused_existing: false,
      file_sha256: "a".repeat(64),
      content_sha256: "b".repeat(64),
      manifest_sha256: "c".repeat(64),
      manifest_json: "{}",
      wrapped_key_ref: "d".repeat(64),
      source_paper_content_hash: "e".repeat(64),
      source_manifest_hash: "f".repeat(64),
      central_storage_path: "ctr-pub-1/assign-pub-1/v1/pkg-pub-1.sep3b",
      error_detail: null,
      latest_download: downloaded
        ? {
            public_id: "dl-pub-1",
            package_public_id: "pkg-pub-1",
            centre_code: "CTR-NORTH",
            centre_name: "North Zone Hub",
            status: "COMPLETED",
            etag: "a".repeat(64),
            total_bytes: 2048,
            bytes_downloaded: 2048,
            chunk_size: 1024,
            total_chunks: 2,
            verified_chunks: 2,
            progress_percent: 100,
            centre_storage_path: "ctr-pub-1/assign-pub-1/v1/pkg-pub-1.sep3b",
            error_detail: null,
            started_by_username: "admin",
            started_at: "2026-12-10T10:05:00Z",
            completed_at: "2026-12-10T10:05:01Z",
            updated_at: "2026-12-10T10:05:01Z",
          }
        : null,
      latest_verification: verified
        ? {
            public_id: "ver-pub-1",
            package_public_id: "pkg-pub-1",
            mode: "ONLINE",
            overall_status: "PASS",
            failure_reason: null,
            checks: [
              {
                name: "manifest_signature",
                status: "PASS",
                detail: "Valid Ed25519 signature",
                checked_at: "2026-12-10T10:06:00Z",
              },
            ],
            verified_by_username: "admin",
            verified_at: "2026-12-10T10:06:00Z",
          }
        : null,
      latest_readiness: readinessChecked
        ? {
            public_id: "rc-pub-1",
            assignment_public_id: "assign-pub-1",
            package_public_id: "pkg-pub-1",
            package_version: 1,
            status: "READY_FOR_OFFLINE_EXAM",
            is_valid: !revokeReason,
            invalidation_reason: revokeReason ? `Package revoked: ${revokeReason}` : null,
            checks: [
              {
                name: "package_generated",
                status: "PASS",
                detail: "Package v1 active",
                checked_at: "2026-12-10T10:07:00Z",
              },
            ],
            checked_by_username: "admin",
            checked_at: "2026-12-10T10:07:00Z",
          }
        : null,
    });

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/me") {
        return jsonResponse({
          username: "admin",
          role: "ADMIN",
          is_active: true,
          created_at: "2026-12-10T10:00:00Z",
        });
      }
      if (url.startsWith("/api/admin/assignments?") || url === "/api/admin/assignments") {
        return jsonResponse({
          items: [
            {
              public_id: "assign-pub-1",
              status: "SCHEDULED",
              exam_session: {
                public_id: "sess-pub-1",
                title: "National Cyber Exam",
                exam_date: "2027-08-01",
                start_utc: "2027-08-01T03:30:00Z",
                end_utc: "2027-08-01T05:00:00Z",
                timezone: "Asia/Kolkata",
                duration_minutes: 90,
                assignment_count: 1,
                created_by_username: "admin",
                created_at: "2026-12-10T10:00:00Z",
                updated_at: "2026-12-10T10:00:00Z",
              },
              centre: {
                public_id: "ctr-pub-1",
                centre_code: "CTR-NORTH",
                name: "North Zone Hub",
                city: "Bengaluru",
                state: "Karnataka",
                country: "India",
                is_active: true,
              },
              batch_public_id: "batch-pub-1",
              paper_public_id: "paper-pub-1",
              paper_index: 1,
              paper_content_hash_snapshot: "e".repeat(64),
              manifest_hash_snapshot: "f".repeat(64),
              release_policy: null,
              created_by_username: "admin",
              updated_by_username: null,
              revoked_by_username: null,
              revoked_at: null,
              revoke_reason: null,
              created_at: "2026-12-10T10:00:00Z",
              updated_at: "2026-12-10T10:00:00Z",
            },
          ],
          total: 1,
          page: 1,
          page_size: 100,
          total_pages: 1,
        });
      }
      if (url.startsWith("/api/admin/centres")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 100, total_pages: 1 });
      }
      if (url.startsWith("/api/admin/packages?") && !init?.method) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 15, total_pages: 1 });
      }
      if (url === "/api/admin/packages/generate" && init?.method === "POST") {
        return jsonResponse(buildPkgDetail(), 201);
      }
      if (url === "/api/admin/packages/pkg-pub-1" && !init?.method) {
        return jsonResponse(buildPkgDetail());
      }
      if (url === "/api/admin/packages/assignments/assign-pub-1/versions") {
        return jsonResponse([buildPkgDetail()]);
      }
      if (url === "/api/admin/packages/pkg-pub-1/download/start" && init?.method === "POST") {
        downloaded = true;
        return jsonResponse(buildPkgDetail().latest_download);
      }
      if (url === "/api/admin/packages/pkg-pub-1/verify" && init?.method === "POST") {
        verified = true;
        pkgStatus = "ACTIVE";
        return jsonResponse(buildPkgDetail().latest_verification);
      }
      if (
        url === "/api/admin/packages/assignments/assign-pub-1/readiness" &&
        init?.method === "POST"
      ) {
        readinessChecked = true;
        return jsonResponse(buildPkgDetail().latest_readiness);
      }
      if (url === "/api/admin/packages/pkg-pub-1/revoke" && init?.method === "POST") {
        pkgStatus = "REVOKED";
        isCurrent = false;
        revokeReason = "Audit hold";
        return jsonResponse(buildPkgDetail());
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/admin/packages");
    await screen.findByRole("heading", { name: /encrypted exam packages/i });
    expect(screen.getByRole("link", { name: /encrypted packages/i })).toBeInTheDocument();

    // Generate package -> redirects to PackageDetailPage
    const genBtn = await screen.findByRole("button", { name: /generate encrypted package/i });
    await user.click(genBtn);
    await screen.findByRole("heading", { name: /national cyber exam — ctr-north \(v1\)/i });

    // Download -> Verify -> Readiness
    await user.click(screen.getByRole("button", { name: /download to centre store/i }));
    await screen.findByText(/2048 \/ 2048 bytes/i);

    await user.click(screen.getByRole("button", { name: /verify centre package/i }));
    await screen.findByText(/valid ed25519 signature/i);

    await user.click(screen.getByRole("button", { name: /check offline readiness/i }));
    await screen.findByText(/^READY_FOR_OFFLINE_EXAM$/);

    // Revoke requires reason & confirmation
    await user.click(screen.getByRole("button", { name: /^revoke package$/i }));
    await user.click(screen.getByRole("button", { name: /confirm revoke package/i }));
    await screen.findByText(/revocation requires a reason/i);

    await user.type(screen.getByLabelText(/revocation reason/i), "Audit hold");
    await user.click(screen.getByRole("button", { name: /confirm revoke package/i }));
    await waitFor(() => {
      expect(screen.getByText(/readiness invalidated/i)).toBeInTheDocument();
    });
  });
});
