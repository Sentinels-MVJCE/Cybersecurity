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

describe("Phase 3D Offline CBT & Admin Monitor UI", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("completes candidate login, single-question navigation, autosave, and irreversible submission", async () => {
    const user = userEvent.setup();
    let submitted = false;
    let savedSlot: number | null = null;
    let currentRev = 0;

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/me") {
        return jsonResponse({ detail: "Not logged in" }, 401);
      }
      if (url === "/api/cbt/login" && init?.method === "POST") {
        return jsonResponse({
          candidate_public_id: "cand-1",
          assignment_public_id: "assign-1",
          centre_code: "CTR-NORTH",
          centre_name: "North Hub",
          session_title: "Offline Cyber Exam",
          roll_number: "CAND-001",
          full_name: "Alice Exam",
          seat_label: "S-1",
          status: "IN_PROGRESS",
          total_questions: 2,
          answered_indices: [],
          current_revisions: {},
          started_at: "2026-12-10T10:00:00Z",
          deadline_at: "2026-12-10T11:30:00Z",
          server_utc: "2026-12-10T10:01:00Z",
          remaining_seconds: 5340,
          submitted_at: null,
          submission_receipt_code: null,
        });
      }
      if (url === "/api/cbt/me" && !init?.method) {
        return jsonResponse({
          candidate_public_id: "cand-1",
          assignment_public_id: "assign-1",
          centre_code: "CTR-NORTH",
          centre_name: "North Hub",
          session_title: "Offline Cyber Exam",
          roll_number: "CAND-001",
          full_name: "Alice Exam",
          seat_label: "S-1",
          status: submitted ? "SUBMITTED" : "IN_PROGRESS",
          total_questions: 2,
          answered_indices: savedSlot !== null ? [0] : [],
          current_revisions: savedSlot !== null ? { "q-ref-1": currentRev } : {},
          started_at: "2026-12-10T10:00:00Z",
          deadline_at: "2026-12-10T11:30:00Z",
          server_utc: "2026-12-10T10:01:00Z",
          remaining_seconds: 5340,
          submitted_at: submitted ? "2026-12-10T10:05:00Z" : null,
          submission_receipt_code: submitted ? "SUB-AABBCCDDEEFF" : null,
        });
      }
      if (url === "/api/cbt/questions/0") {
        return jsonResponse({
          question_index: 0,
          total_questions: 2,
          question_ref: "q-ref-1",
          topic_name: "Network Security",
          text: "Which protocol secures HTTPS?",
          options: [
            { slot_index: 0, label: "A", text: "FTP" },
            { slot_index: 1, label: "B", text: "TLS" },
            { slot_index: 2, label: "C", text: "Telnet" },
            { slot_index: 3, label: "D", text: "ICMP" },
          ],
          selected_slot_index: savedSlot,
          revision: currentRev,
          server_utc: "2026-12-10T10:01:00Z",
          deadline_at: "2026-12-10T11:30:00Z",
          remaining_seconds: 5340,
        });
      }
      if (url === "/api/cbt/answers" && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        savedSlot = body.selected_slot_index;
        currentRev = body.revision;
        return jsonResponse({
          question_ref: body.question_ref,
          selected_slot_index: savedSlot,
          revision: currentRev,
          client_request_id: body.client_request_id,
          idempotent_replay: false,
          saved_at: "2026-12-10T10:02:00Z",
          server_utc: "2026-12-10T10:02:00Z",
          remaining_seconds: 5280,
        });
      }
      if (url === "/api/cbt/submit" && init?.method === "POST") {
        submitted = true;
        return jsonResponse({
          candidate_public_id: "cand-1",
          assignment_public_id: "assign-1",
          status: "SUBMITTED",
          total_answered: 1,
          total_questions: 2,
          submission_digest_sha256: "a".repeat(64),
          receipt_code: "SUB-AABBCCDDEEFF",
          submitted_at: "2026-12-10T10:05:00Z",
          idempotent_replay: false,
        });
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/cbt/login");
    await screen.findByRole("heading", { name: /offline cbt terminal/i });

    await user.type(screen.getByLabelText(/centre code/i), "CTR-NORTH");
    await user.type(screen.getByLabelText(/exam assignment reference/i), "assign-1");
    await user.type(screen.getByLabelText(/roll number/i), "CAND-001");
    const pinInput = screen.getByLabelText(/one-time exam passcode/i) as HTMLInputElement;
    await user.type(pinInput, "Pin1234!");
    await user.click(screen.getByRole("button", { name: /start \/ resume examination/i }));

    await waitFor(() => expect(pinInput.value).toBe(""));
    await screen.findByText(/which protocol secures https\?/i);

    await user.click(screen.getByLabelText(/B\. TLS/i));
    await screen.findByText(/saved \(rev #1\)/i);

    await user.click(screen.getByRole("button", { name: /^submit examination$/i }));
    await user.click(screen.getByRole("button", { name: /confirm final irreversible submit/i }));
    await screen.findByText(/SUB-AABBCCDDEEFF/i);
  });

  it("hides CBT Monitor & Sync nav from SETTER", async () => {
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
      if (url === "/api/setter/questions") return jsonResponse([]);
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/setter");
    await screen.findByRole("heading", { name: /setter dashboard/i });
    expect(screen.queryByRole("link", { name: /cbt monitor/i })).not.toBeInTheDocument();
  });
});
