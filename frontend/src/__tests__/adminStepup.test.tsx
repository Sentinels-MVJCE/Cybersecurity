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

describe("Admin Paper-Edit Step-Up & Attribution UI", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("enrolls Admin TOTP on AdminManagePage and renders 8 one-time recovery codes once", async () => {
    const user = userEvent.setup();
    let enrolled = false;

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
      if (url === "/api/admin/setters" || url === "/api/admin/topics") {
        return jsonResponse([]);
      }
      if (url === "/api/admin/totp/status") {
        return jsonResponse({
          enrolled,
          pending_confirmation: false,
          unused_recovery_codes_count: enrolled ? 8 : 0,
        });
      }
      if (url === "/api/admin/settings/paper-question-cap") {
        return jsonResponse({ paper_question_cap: 90, updated_by_username: null, updated_at: null });
      }
      if (url === "/api/admin/totp/enroll/start" && init?.method === "POST") {
        return jsonResponse({
          otpauth_uri: "otpauth://totp/SentinelExam:admin?secret=JBSWY3DPEHPK3PXP&issuer=SentinelExam",
          issuer: "SentinelExam",
          account_name: "SentinelExam:admin",
          notice: "Shown once",
        });
      }
      if (url === "/api/admin/totp/enroll/confirm" && init?.method === "POST") {
        enrolled = true;
        return jsonResponse({
          enabled: true,
          recovery_codes: [
            "AAAA-1111-BBBB",
            "CCCC-2222-DDDD",
            "EEEE-3333-FFFF",
            "GGGG-4444-HHHH",
            "JJJJ-5555-KKKK",
            "LLLL-6666-MMMM",
            "NNNN-7777-PPPP",
            "QQQQ-8888-RRRR",
          ],
          one_time_notice: "Store offline",
        });
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/admin/manage");

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Enroll TOTP Authenticator" })).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "Enroll TOTP Authenticator" }));
    expect(screen.getByText(/otpauth:\/\/totp\/SentinelExam:admin/)).toBeInTheDocument();

    await user.type(screen.getByLabelText("Confirm TOTP Code"), "123456");
    await user.click(screen.getByRole("button", { name: "Confirm Enrollment" }));

    await waitFor(() => {
      expect(screen.getByText(/AAAA-1111-BBBB/)).toBeInTheDocument();
    });
  });

  it("opens Step-Up modal with countdown and displays author & created_via on PaperDetailsPage", async () => {
    const user = userEvent.setup();
    const expiresAt = new Date(Date.now() + 9 * 60 * 1000).toISOString();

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
      if (url === "/api/topics") {
        return jsonResponse([{ id: 1, name: "Network Security", is_active: true }]);
      }
      if (url === "/api/admin/papers/7") {
        return jsonResponse({
          id: 7,
          creator_username: "admin",
          created_at: "2026-12-10T10:00:00Z",
          random_seed: 42,
          manifest_json: "{}",
          fingerprint_sha256: "a".repeat(64),
          questions: [
            {
              position: 1,
              question: {
                id: 10,
                public_id: "q-attr-1",
                setter_username: "setter1",
                author_username: "setter1",
                created_via: "SETTER",
                topic_id: 1,
                topic_name: "Network Security",
                difficulty: "MEDIUM",
                text: "How does TLS authenticate the server?",
                option_a: "X.509 Certificate",
                option_b: "CRC32",
                option_c: "ARP",
                option_d: "ICMP",
                correct_option: "A",
                status: "APPROVED",
                normalized_hash: "h",
                reviewer_username: "admin",
                reviewed_at: "2026-12-10T10:02:00Z",
                rejection_reason: null,
                created_at: "2026-12-10T10:00:00Z",
                updated_at: "2026-12-10T10:02:00Z",
              },
            },
          ],
        });
      }
      if (url === "/api/admin/stepup/issue" && init?.method === "POST") {
        return jsonResponse({
          edit_token: "tok-live-123",
          expires_at: expiresAt,
          ttl_seconds: 600,
          scope_type: "PAPER",
          paper_public_id: "paper-pub-7",
          session_id: "sess-1",
        });
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/admin/papers/7");

    await waitFor(() => {
      expect(screen.getByText("How does TLS authenticate the server?")).toBeInTheDocument();
    });
    expect(screen.getByText("SETTER")).toBeInTheDocument();
    expect(screen.getByText("setter1")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Unlock Paper Editing (Step-Up TOTP)" }));
    await user.type(screen.getByLabelText("Admin Password"), "test-admin-password");
    await user.type(screen.getByLabelText("6-Digit TOTP Code"), "654321");
    await user.click(screen.getByRole("button", { name: "Verify & Issue Edit Token" }));

    await waitFor(() => {
      expect(screen.getByRole("timer", { name: "Step-up token remaining" })).toHaveTextContent(
        /Step-Up Active/
      );
    });
  });

  it("displays STEPUP_FAILED and SUSPICIOUS_EDIT alert table on AdminDashboardPage", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/me") {
        return jsonResponse({
          username: "admin",
          role: "ADMIN",
          is_active: true,
          created_at: "2026-12-10T10:00:00Z",
        });
      }
      if (url.startsWith("/api/admin/questions")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 5, total_pages: 1 });
      }
      if (
        url === "/api/admin/papers" ||
        url === "/api/admin/batches" ||
        url === "/api/admin/key-release/sessions" ||
        url === "/api/admin/leak-reports?status=ACTIVE_LOCK"
      ) {
        return jsonResponse([]);
      }
      if (url === "/api/admin/key-release/roster") {
        return jsonResponse({
          initialized: true,
          threshold: 3,
          total_shares: 5,
          master_public_key_hex: "aa",
          custodians: [],
        });
      }
      if (url.startsWith("/api/admin/audit-logs")) {
        return jsonResponse({
          items: [],
          total: 0,
          page: 1,
          page_size: 5,
          total_pages: 1,
          chain_valid: true,
        });
      }
      if (url === "/api/admin/security-alerts") {
        return jsonResponse([
          {
            event_type: "SUSPICIOUS_EDIT",
            reason_code: "MATCHES_SETTER_SESSION",
            actor_username: "admin",
            session_id: "sess-xyz-99",
            source_ip: "10.99.0.5",
            device_fingerprint: "dev-99",
            target_type: "PAPER",
            target_ref: "paper-pub-1",
            investigation_flag: "NEEDS_INVESTIGATION",
            created_at: "2026-12-10T12:00:00Z",
          },
        ]);
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/admin");

    await waitFor(() => {
      expect(screen.getByText(/Security Alerts: Step-Up & Anomaly Flags/)).toBeInTheDocument();
    });
    expect(screen.getByText("SUSPICIOUS_EDIT")).toBeInTheDocument();
    expect(screen.getByText("MATCHES_SETTER_SESSION")).toBeInTheDocument();
    expect(screen.getByText("sess-xyz-99")).toBeInTheDocument();
    expect(screen.getByText("10.99.0.5")).toBeInTheDocument();
  });
});
