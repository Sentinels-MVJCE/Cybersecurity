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

describe("Leak-Response Lock UI", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("shares immediately without confirmation, posts report before Web Share, and sends decoy reference only", async () => {
    const user = userEvent.setup();
    const callOrder: string[] = [];
    const secretQuestionText = "TOP SECRET VECTOR SPACE QUESTION TEXT 9912?";
    const shareMock = vi.fn(async (data: ShareData) => {
      callOrder.push(`share:${data.text ?? ""}`);
    });
    vi.stubGlobal("navigator", {
      ...window.navigator,
      share: shareMock,
      clipboard: { writeText: vi.fn(async () => {}) },
    });

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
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
        return jsonResponse({
          items: [
            {
              public_id: "q_pub_share_101",
              topic_id: 1,
              topic_name: "Network Security",
              difficulty: "MEDIUM",
              text: secretQuestionText,
              option_a: "Secret Option A",
              option_b: "Secret Option B",
              option_c: "Secret Option C",
              option_d: "Secret Option D",
              correct_option: "A",
              status: "APPROVED",
              rejection_reason: null,
              replaces_question_public_id: null,
              reviewed_at: "2026-12-10T10:05:00Z",
              created_at: "2026-12-10T10:00:00Z",
              updated_at: "2026-12-10T10:05:00Z",
            },
          ],
          total: 1,
          page: 1,
          page_size: 20,
          total_pages: 1,
        });
      }
      if (url === "/api/leak-reports" && init?.method === "POST") {
        callOrder.push("post_leak_report");
        const body = JSON.parse(String(init.body));
        expect(body.question_public_id).toBe("q_pub_share_101");
        expect(body.source).toBe("SHARE_CLICK");
        expect(typeof body.client_request_id).toBe("string");
        return jsonResponse(
          {
            public_id: "leak-rep-101",
            source: "SHARE_CLICK",
            reporter_username: "setter1",
            question_public_id: "q_pub_share_101",
            paper_public_id: null,
            session_public_id: null,
            client_request_id: body.client_request_id,
            reason: "Question shared via external trigger",
            investigation_flag: "STANDARD",
            status: "ACTIVE_LOCK",
            replacement_question_public_id: null,
            resolved_by_username: null,
            resolution_reason: null,
            resolved_at: null,
            created_at: "2026-12-10T11:00:00Z",
            idempotent_replay: false,
            locked_papers_count: 1,
            revoked_packages_count: 1,
            invalidated_releases_count: 1,
            decoy_share: {
              title: "SentinelExam Reference Check",
              text: "Reference verification notice for item q_pub_share_101.",
              reference_id: "q_pub_share_101",
              url: "https://sentinelexam.local/ref/q_pub_share_101",
            },
          },
          201
        );
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/setter");

    await waitFor(() => {
      expect(screen.getByText(secretQuestionText)).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "Share" }));
    expect(
      screen.queryByText(/Sharing a question locks the whole paper/i)
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("dialog", { name: /Confirm share lock/i })
    ).not.toBeInTheDocument();

    await waitFor(() => {
      expect(shareMock).toHaveBeenCalledTimes(1);
    });

    // Must report to server FIRST before calling navigator.share
    expect(callOrder[0]).toBe("post_leak_report");
    expect(callOrder[1]).toContain("q_pub_share_101");

    // Decoy payload and fallback links must never leak question text or options
    const sharedArg = shareMock.mock.calls[0][0];
    const sharedCombined = `${sharedArg.title} ${sharedArg.text} ${sharedArg.url}`;
    expect(sharedCombined).not.toContain(secretQuestionText);
    expect(sharedCombined).not.toContain("Secret Option A");
    expect(screen.getByRole("link", { name: "WhatsApp" })).toHaveAttribute(
      "href",
      expect.stringContaining("https://wa.me/?text=")
    );
    expect(screen.getByRole("link", { name: "Telegram" })).toHaveAttribute(
      "href",
      expect.stringContaining("https://t.me/share/url")
    );
    expect(screen.getByRole("link", { name: "Email" })).toHaveAttribute(
      "href",
      expect.stringContaining("mailto:")
    );
  });

  it("displays Admin Leak-Response Lock banner and submits replacement unlock", async () => {
    const user = userEvent.setup();
    let unlocked = false;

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
      if (url.startsWith("/api/admin/questions")) {
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 5, total_pages: 1 });
      }
      if (url === "/api/admin/papers" || url === "/api/admin/batches" || url === "/api/admin/key-release/sessions") {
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
        return jsonResponse({ items: [], total: 0, page: 1, page_size: 5, total_pages: 1, chain_valid: true });
      }
      if (url === "/api/admin/leak-reports?status=ACTIVE_LOCK") {
        return jsonResponse(
          unlocked
            ? []
            : [
                {
                  public_id: "leak-rep-adm-1",
                  source: "CANDIDATE_CLICK",
                  reporter_username: "CAND-01",
                  question_public_id: "q_leaked_1",
                  paper_public_id: "paper_pub_1",
                  session_public_id: "sess_pub_1",
                  client_request_id: "req-cand-1",
                  reason: "Candidate share trigger",
                  investigation_flag: "NEEDS_INVESTIGATION",
                  status: "ACTIVE_LOCK",
                  replacement_question_public_id: null,
                  resolved_by_username: null,
                  resolution_reason: null,
                  resolved_at: null,
                  created_at: "2026-12-10T11:30:00Z",
                  idempotent_replay: false,
                  locked_papers_count: 1,
                  revoked_packages_count: 1,
                  invalidated_releases_count: 1,
                },
              ]
        );
      }
      if (url === "/api/admin/security-alerts") {
        return jsonResponse([]);
      }
      if (url === "/api/admin/stepup/issue" && init?.method === "POST") {
        return jsonResponse({
          edit_token: "stepup-tok-adm-1",
          expires_at: new Date(Date.now() + 600_000).toISOString(),
          ttl_seconds: 600,
          scope_type: "PAPER",
          paper_public_id: "paper_pub_1",
          session_id: "sess-1",
        });
      }
      if (
        url === "/api/admin/leak-reports/leak-rep-adm-1/unlock-with-replacement" &&
        init?.method === "POST"
      ) {
        unlocked = true;
        return jsonResponse({
          report_public_id: "leak-rep-adm-1",
          status: "RESOLVED_REPLACED",
          regenerated_paper_public_ids: ["paper_pub_new"],
          repackaged_package_public_ids: ["pkg_pub_v2"],
          requires_fresh_phase3c_release: true,
          resolution_reason: "Approved replacement inserted",
        });
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/admin");

    await waitFor(() => {
      expect(screen.getByText(/Leak-Response Lock Alert/)).toBeInTheDocument();
    });
    expect(screen.getByText(/NEEDS_INVESTIGATION/)).toBeInTheDocument();

    await user.type(
      screen.getByLabelText("Replacement question reference for leak-rep-adm-1"),
      "q_replacement_99"
    );
    await user.type(
      screen.getByLabelText("Unlock reason for leak-rep-adm-1"),
      "Approved replacement inserted"
    );
    await user.click(screen.getByRole("button", { name: "Approve Unlock with Replacement" }));

    // Admin step-up modal opens before unlock API proceeds
    await user.type(screen.getByLabelText("Admin Password"), "test-admin-password");
    await user.type(screen.getByLabelText("6-Digit TOTP Code"), "123456");
    await user.click(screen.getByRole("button", { name: "Verify & Issue Edit Token" }));

    await waitFor(() => {
      expect(screen.getByText(/Fresh Phase 3C release is required/)).toBeInTheDocument();
    });
  });

  it("hides the Share button on CandidateExamPage when CANDIDATE_SHARE_ENABLED is false", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/me") {
        return jsonResponse({}, 401);
      }
      if (url === "/api/cbt/share-config") {
        return jsonResponse({ candidate_share_enabled: false });
      }
      if (url === "/api/cbt/me") {
        return jsonResponse({
          candidate_public_id: "cand-pub-1",
          roll_number: "CAND-01",
          full_name: "Alice Candidate",
          centre_code: "CTR-01",
          session_title: "Security Exam",
          status: "IN_PROGRESS",
          total_questions: 1,
          answered_indices: [],
          current_revisions: {},
          started_at: "2026-12-10T10:00:00Z",
          deadline_at: "2026-12-10T12:00:00Z",
          server_utc: "2026-12-10T10:05:00Z",
          remaining_seconds: 6900,
          submitted_at: null,
          submission_receipt_code: null,
        });
      }
      if (url === "/api/cbt/questions/0") {
        return jsonResponse({
          question_index: 0,
          total_questions: 1,
          question_ref: "q_cand_1",
          topic_name: "Crypto",
          text: "Which mode provides AEAD?",
          options: [
            { slot_index: 0, label: "A", text: "AES-GCM" },
            { slot_index: 1, label: "B", text: "ECB" },
            { slot_index: 2, label: "C", text: "CBC-only" },
            { slot_index: 3, label: "D", text: "RC4" },
          ],
          selected_slot_index: null,
          revision: 0,
          server_utc: "2026-12-10T10:05:00Z",
          deadline_at: "2026-12-10T12:00:00Z",
          remaining_seconds: 6900,
        });
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/cbt/exam");

    await waitFor(() => {
      expect(screen.getByText("Which mode provides AEAD?")).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: "Share" })).not.toBeInTheDocument();
  });
});
