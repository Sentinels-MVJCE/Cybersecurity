import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppRoutes } from "../App";
import { AuthProvider } from "../context/AuthContext";

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderWithRouter(initialPath: string) {
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </MemoryRouter>
  );
}

describe("Phase 3C Secure Release UI", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("hides Secure Release nav from SETTER", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/me") {
        return jsonResponse({
          username: "setter1",
          role: "SETTER",
          is_active: true,
          created_at: "2026-12-10T10:00:00Z",
        });
      }
      if (url === "/api/setter/questions") {
        return jsonResponse([]);
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/setter");
    await screen.findByRole("heading", { name: /setter dashboard/i });
    expect(screen.queryByRole("link", { name: /secure release/i })).not.toBeInTheDocument();
  });

  it("provisions auth code, clears ephemeral inputs, collects custodian shares, unlocks, and revokes", async () => {
    const user = userEvent.setup();
    let releaseState:
      | null
      | {
          status:
            | "PENDING"
            | "VERIFYING"
            | "AUTHORIZED"
            | "DECRYPTED"
            | "FAILED"
            | "INTERRUPTED"
            | "REVOKED"
            | "EXPIRED";
          approvals: number;
          inMemoryPlaintext: boolean;
          revokeReason: string | null;
        } = null;
    let codeStatus: "ACTIVE" | "USED" | "REVOKED" = "ACTIVE";
    let codeIssued = false;

    const buildReleaseObj = () => ({
      public_id: "rel-pub-1",
      assignment_public_id: "assign-pub-1",
      centre_public_id: "ctr-pub-1",
      centre_code: "CTR-NORTH",
      centre_name: "North Zone Hub",
      session_public_id: "sess-pub-1",
      session_title: "National Cyber Exam",
      start_utc: "2027-08-01T03:30:00Z",
      end_utc: "2027-08-01T05:00:00Z",
      timezone: "UTC",
      package_public_id: "pkg-pub-1",
      package_version: 1,
      package_status: "ACTIVE",
      status: releaseState!.status,
      required_threshold: 3,
      approvals_collected: releaseState!.approvals,
      in_memory_shares_present:
        releaseState!.status === "DECRYPTED" || releaseState!.status === "REVOKED"
          ? 0
          : releaseState!.approvals,
      in_memory_plaintext_active: releaseState!.inMemoryPlaintext,
      approvals: Array.from({ length: releaseState!.approvals }, (_, idx) => ({
        custodian_username: `admin${idx === 0 ? "" : idx + 1}`,
        share_index: idx + 1,
        approved_at: "2026-12-10T10:15:00Z",
      })),
      current_user_is_custodian: true,
      current_user_has_approved: false,
      initiated_by_username: "admin",
      initiated_at: "2026-12-10T10:10:00Z",
      code_verified_at: "2026-12-10T10:10:00Z",
      verified_at: releaseState!.status === "DECRYPTED" ? "2026-12-10T10:20:00Z" : null,
      authorized_at:
        releaseState!.approvals >= 3 ? "2026-12-10T10:18:00Z" : null,
      decrypted_at: releaseState!.status === "DECRYPTED" ? "2026-12-10T10:21:00Z" : null,
      expires_at: releaseState!.status === "DECRYPTED" ? "2026-12-10T14:21:00Z" : null,
      revocation_check_status:
        releaseState!.status === "DECRYPTED" ? "ONLINE_CHECKED" : null,
      deployment_mode: "CENTRAL_ONLINE",
      verification_checks:
        releaseState!.status === "DECRYPTED"
          ? [
              {
                name: "manifest_signature",
                status: "PASS",
                detail: "Valid Ed25519 signature",
                checked_at: "2026-12-10T10:20:00Z",
              },
            ]
          : [],
      failure_reason: null,
      revoked_by_username: releaseState!.status === "REVOKED" ? "admin" : null,
      revoked_at: releaseState!.status === "REVOKED" ? "2026-12-10T10:25:00Z" : null,
      revoke_reason: releaseState!.revokeReason,
      created_at: "2026-12-10T10:10:00Z",
      updated_at: "2026-12-10T10:20:00Z",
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
      if (url.startsWith("/api/admin/assignments?")) {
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
                timezone: "UTC",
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
      if (url.startsWith("/api/admin/packages?")) {
        return jsonResponse({
          items: [
            {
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
              is_current: true,
              status: "ACTIVE",
              format_version: "1.0",
              size_bytes: 2048,
              chunk_size: 1024,
              file_sha256_prefix: "aaaa",
              content_sha256_prefix: "bbbb",
              manifest_sha256_prefix: "cccc",
              signing_key_id: "ed25519-key-1",
              recipient_key_ref: "system-master",
              latest_download_status: "COMPLETED",
              latest_verification_status: "PASS",
              latest_readiness_status: "READY_FOR_OFFLINE_EXAM",
              latest_readiness_valid: true,
              revoke_reason: null,
              revoked_by_username: null,
              revoked_at: null,
              created_by_username: "admin",
              created_at: "2026-12-10T10:00:00Z",
              updated_at: "2026-12-10T10:00:00Z",
              reused_existing: false,
            },
          ],
          total: 1,
          page: 1,
          page_size: 5,
          total_pages: 1,
        });
      }
      if (url.startsWith("/api/admin/releases/auth-codes") && !init?.method) {
        return jsonResponse(
          codeIssued
            ? [
                {
                  public_id: "code-pub-1",
                  assignment_public_id: "assign-pub-1",
                  centre_public_id: "ctr-pub-1",
                  centre_code: "CTR-NORTH",
                  session_public_id: "sess-pub-1",
                  session_title: "National Cyber Exam",
                  package_public_id: "pkg-pub-1",
                  package_version: 1,
                  format_version: "V1",
                  status: codeStatus,
                  expires_at: "2027-08-01T10:00:00Z",
                  created_by_username: "admin",
                  created_at: "2026-12-10T10:00:00Z",
                  used_at: codeStatus === "USED" ? "2026-12-10T10:10:00Z" : null,
                  used_by_username: codeStatus === "USED" ? "admin" : null,
                  revoked_at: null,
                  revoked_by_username: null,
                  revoke_reason: null,
                },
              ]
            : []
        );
      }
      if (url === "/api/admin/releases/auth-codes" && init?.method === "POST") {
        codeIssued = true;
        codeStatus = "ACTIVE";
        return jsonResponse(
          {
            auth_code_record: {
              public_id: "code-pub-1",
              assignment_public_id: "assign-pub-1",
              centre_public_id: "ctr-pub-1",
              centre_code: "CTR-NORTH",
              session_public_id: "sess-pub-1",
              session_title: "National Cyber Exam",
              package_public_id: "pkg-pub-1",
              package_version: 1,
              format_version: "V1",
              status: "ACTIVE",
              expires_at: "2027-08-01T10:00:00Z",
              created_by_username: "admin",
              created_at: "2026-12-10T10:00:00Z",
            },
            raw_authorization_code: "V1-AAAAA-BBBBB-CCCCC-DDDDD-EEEEE-FFFFF-GGGGG-HHHHH-IIIII-JJJJJ-KK-CSUM1234",
            one_time_notice: "Record once; cannot be retrieved again.",
          },
          201
        );
      }
      if (url === "/api/admin/releases/assignments/assign-pub-1" && !init?.method) {
        if (!releaseState) return jsonResponse({ detail: "Not found" }, 404);
        return jsonResponse(buildReleaseObj());
      }
      if (url === "/api/admin/releases/validate-code" && init?.method === "POST") {
        codeStatus = "USED";
        releaseState = {
          status: "PENDING",
          approvals: 0,
          inMemoryPlaintext: false,
          revokeReason: null,
        };
        return jsonResponse(buildReleaseObj());
      }
      if (url === "/api/admin/releases/rel-pub-1/shares" && init?.method === "POST") {
        releaseState = {
          status: "AUTHORIZED",
          approvals: 3,
          inMemoryPlaintext: false,
          revokeReason: null,
        };
        return jsonResponse(buildReleaseObj());
      }
      if (url === "/api/admin/releases/rel-pub-1/unlock" && init?.method === "POST") {
        releaseState = {
          status: "DECRYPTED",
          approvals: 3,
          inMemoryPlaintext: true,
          revokeReason: null,
        };
        return jsonResponse(buildReleaseObj());
      }
      if (url === "/api/admin/releases/rel-pub-1/revoke" && init?.method === "POST") {
        releaseState = {
          status: "REVOKED",
          approvals: 3,
          inMemoryPlaintext: false,
          revokeReason: "Incident response hold",
        };
        return jsonResponse(buildReleaseObj());
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/admin/secure-release");
    await screen.findByRole("heading", { name: /centre secure release/i });
    expect(screen.getByRole("link", { name: /^secure release$/i })).toBeInTheDocument();

    await screen.findByText(/^READY_FOR_OFFLINE_EXAM$/i);
    const provisionBtn = await screen.findByRole("button", {
      name: /generate authorization code/i,
    });
    expect(provisionBtn).toBeEnabled();
    await user.click(provisionBtn);
    await screen.findByText(/one-time centre authorization code/i);

    const codeInput = screen.getByLabelText(/centre authorization code \(base32\)/i) as HTMLInputElement;
    expect(codeInput.autocomplete).toBe("off");
    await user.type(codeInput, "V1-AAAAA-BBBBB-CCCCC-DDDDD-EEEEE-FFFFF-GGGGG-HHHHH-IIIII-JJJJJ-KK-CSUM1234");
    await user.click(screen.getByRole("button", { name: /validate & begin release/i }));

    // Ephemeral auth code input cleared immediately
    await waitFor(() => expect(codeInput.value).toBe(""));
    await screen.findByText(/3\. in-memory shamir 3-of-5 custodian approvals/i);

    const shareInput = screen.getByLabelText(/authenticated custodian shamir share/i) as HTMLInputElement;
    expect(shareInput.autocomplete).toBe("off");
    await user.type(shareInput, "SSS1:1:abc123def456");
    await user.click(screen.getByRole("button", { name: /submit custodian share/i }));

    await waitFor(() => expect(shareInput.value).toBe(""));
    const unlockBtn = await screen.findByRole("button", {
      name: /verify package & unlock in memory/i,
    });
    await user.click(unlockBtn);

    await screen.findAllByText(/^DECRYPTED$/);

    // Revoke requires reason & wipes handle
    await user.type(screen.getByLabelText(/revoke & wipe memory reason/i), "Incident response hold");
    await user.click(screen.getByRole("button", { name: /revoke & wipe release/i }));
    await screen.findAllByText(/^REVOKED$/);
  });
});
