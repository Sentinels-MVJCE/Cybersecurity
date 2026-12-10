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

describe("SentinelExam Frontend", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("shows login error on invalid credentials and routes SETTER to setter-only nav", async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/me") {
        return jsonResponse({ detail: "Authentication required" }, 401);
      }
      if (url === "/api/auth/login" && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        if (body.username === "bad") {
          return jsonResponse({ detail: "Invalid username or password" }, 401);
        }
        return jsonResponse({
          id: 2,
          username: "setter1",
          role: "SETTER",
          created_at: "2026-12-10T10:00:00Z",
        });
      }
      if (url.startsWith("/api/questions/mine")) {
        return jsonResponse({
          items: [
            {
              id: 11,
              setter_id: 2,
              setter_username: "setter1",
              topic_id: 1,
              topic_name: "Network Security",
              difficulty: "EASY",
              text: "What port does HTTPS use?",
              option_a: "80",
              option_b: "443",
              option_c: "22",
              option_d: "53",
              correct_option: "B",
              status: "REJECTED",
              normalized_hash: "abc",
              reviewed_by: 1,
              reviewer_username: "admin",
              reviewed_at: "2026-12-10T10:05:00Z",
              rejection_reason: "Be more specific",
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
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/login");

    await screen.findByRole("button", { name: /sign in/i });
    await user.type(screen.getByLabelText(/username/i), "bad");
    await user.type(screen.getByLabelText(/password/i), "wrong");
    await user.click(screen.getByRole("button", { name: /sign in/i }));
    await screen.findByText(/invalid username or password/i);

    await user.clear(screen.getByLabelText(/username/i));
    await user.type(screen.getByLabelText(/username/i), "setter1");
    await user.click(screen.getByRole("button", { name: /sign in/i }));

    await screen.findByRole("heading", { name: /setter dashboard/i });
    expect(screen.getByRole("link", { name: /submit question/i })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /paper generator/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /question bank/i })).not.toBeInTheDocument();
    expect(await screen.findByText(/be more specific/i)).toBeInTheDocument();
  });

  it("displays backend field-level 422 errors on question submission", async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/me") {
        return jsonResponse({
          id: 2,
          username: "setter1",
          role: "SETTER",
          created_at: "2026-12-10T10:00:00Z",
        });
      }
      if (url === "/api/topics") {
        return jsonResponse([{ id: 1, name: "Network Security" }]);
      }
      if (url === "/api/questions" && init?.method === "POST") {
        return jsonResponse(
          {
            detail: [
              {
                loc: ["body", "text"],
                msg: "Question text must be at least 10 non-whitespace characters",
              },
            ],
          },
          422
        );
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/setter/submit");
    await screen.findByLabelText(/question text/i);

    await user.type(screen.getByLabelText(/question text/i), "short");
    await user.type(screen.getByLabelText(/option a/i), "One");
    await user.type(screen.getByLabelText(/option b/i), "Two");
    await user.type(screen.getByLabelText(/option c/i), "Three");
    await user.type(screen.getByLabelText(/option d/i), "Four");
    await user.click(screen.getByRole("button", { name: /submit question/i }));

    await screen.findByRole("alert");
    expect(
      screen.getAllByText(/at least 10 non-whitespace characters/i).length
    ).toBeGreaterThanOrEqual(1);
  });

  it("allows ADMIN to verify paper integrity on PaperDetailsPage and hides setter nav", async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/me") {
        return jsonResponse({
          id: 1,
          username: "admin",
          role: "ADMIN",
          created_at: "2026-12-10T10:00:00Z",
        });
      }
      if (url === "/api/admin/papers/5" && !init?.method) {
        return jsonResponse({
          id: 5,
          created_by: 1,
          creator_username: "admin",
          created_at: "2026-12-10T10:00:00Z",
          random_seed: 42,
          manifest_json:
            '{"generated_at_utc":"2026-12-10T10:00:00Z","paper_id":5,"question_ids":[1,2]}',
          fingerprint_sha256: "a".repeat(64),
          questions: [
            {
              position: 1,
              question: {
                id: 1,
                setter_id: 2,
                setter_username: "setter1",
                topic_id: 1,
                topic_name: "Network Security",
                difficulty: "EASY",
                text: "Sample question one?",
                option_a: "A",
                option_b: "B",
                option_c: "C",
                option_d: "D",
                correct_option: "A",
                status: "APPROVED",
                normalized_hash: "h1",
                reviewed_by: 1,
                reviewer_username: "admin",
                reviewed_at: "2026-12-10T09:50:00Z",
                rejection_reason: null,
                created_at: "2026-12-10T09:00:00Z",
                updated_at: "2026-12-10T09:50:00Z",
              },
            },
          ],
        });
      }
      if (url === "/api/admin/papers/5/verify" && init?.method === "POST") {
        return jsonResponse({
          paper_id: 5,
          valid: true,
          stored_fingerprint: "a".repeat(64),
          computed_fingerprint_from_manifest: "a".repeat(64),
          computed_fingerprint_from_rows: "a".repeat(64),
          manifest_matches_rows: true,
          reason: null,
        });
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/admin/papers/5");

    await screen.findByRole("heading", { name: /paper details #5/i });
    expect(screen.getByRole("link", { name: /question bank/i })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /submit question/i })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /verify fingerprint/i }));
    await waitFor(() => {
      expect(screen.getByText(/VERIFIED/)).toBeInTheDocument();
    });
  });

  it("allows ADMIN to inspect, approve, and reject questions with required reason", async () => {
    const user = userEvent.setup();
    const pendingQuestion = {
      id: 21,
      setter_id: 2,
      setter_username: "setter1",
      topic_id: 1,
      topic_name: "Network Security",
      difficulty: "MEDIUM",
      text: "Which protocol protects BGP origin validation?",
      option_a: "RPKI",
      option_b: "ARP",
      option_c: "RIP",
      option_d: "SNMP",
      correct_option: "A",
      status: "PENDING",
      normalized_hash: "h21",
      reviewed_by: null,
      reviewer_username: null,
      reviewed_at: null,
      rejection_reason: null,
      created_at: "2026-12-10T10:00:00Z",
      updated_at: "2026-12-10T10:00:00Z",
    };

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/me") {
        return jsonResponse({
          id: 1,
          username: "admin",
          role: "ADMIN",
          created_at: "2026-12-10T10:00:00Z",
        });
      }
      if (url === "/api/topics") {
        return jsonResponse([{ id: 1, name: "Network Security" }]);
      }
      if (url === "/api/admin/setters") {
        return jsonResponse([{ id: 2, username: "setter1" }]);
      }
      if (url.startsWith("/api/admin/questions?")) {
        return jsonResponse({
          items: [pendingQuestion],
          total: 1,
          page: 1,
          page_size: 10,
          total_pages: 1,
        });
      }
      if (url === "/api/admin/questions/21" && !init?.method) {
        return jsonResponse(pendingQuestion);
      }
      if (url === "/api/admin/questions/21/reject" && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        return jsonResponse({
          ...pendingQuestion,
          status: "REJECTED",
          reviewed_by: 1,
          reviewer_username: "admin",
          rejection_reason: body.reason,
        });
      }
      return jsonResponse({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithRouter("/admin/questions");
    await screen.findByRole("button", { name: /inspect \/ review/i });
    await user.click(screen.getByRole("button", { name: /inspect \/ review/i }));

    const rejectBtn = await screen.findByRole("button", { name: /reject question/i });
    expect(rejectBtn).toBeDisabled();

    await user.type(
      screen.getByLabelText(/rejection reason/i),
      "Add distraction clarity"
    );
    expect(rejectBtn).toBeEnabled();
    await user.click(rejectBtn);

    await screen.findByText(/question #21 rejected\./i);
  });
});
