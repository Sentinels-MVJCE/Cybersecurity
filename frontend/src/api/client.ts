import type {
  PaginatedQuestions,
  PaperDetail,
  PaperSummary,
  PaperVerifyResult,
  Question,
  QuestionPayload,
  QuestionStatus,
  SetterSummary,
  Topic,
  User,
} from "./types";

export class ApiError extends Error {
  status: number;
  fieldErrors: Record<string, string>;

  constructor(status: number, message: string, fieldErrors: Record<string, string> = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.fieldErrors = fieldErrors;
  }
}

interface ValidationDetailItem {
  loc?: Array<string | number>;
  msg?: string;
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(path, {
    ...options,
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      ...(options.headers ?? {}),
    },
  });

  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    const fieldErrors: Record<string, string> = {};
    try {
      const data = await response.json();
      if (typeof data?.detail === "string") {
        message = data.detail;
      } else if (Array.isArray(data?.detail)) {
        const items = data.detail as ValidationDetailItem[];
        const messages: string[] = [];
        for (const item of items) {
          const field = item.loc?.[item.loc.length - 1];
          const msg = item.msg ?? "Invalid value";
          messages.push(field ? `${String(field)}: ${msg}` : msg);
          if (field !== undefined) {
            fieldErrors[String(field)] = msg;
          }
        }
        if (messages.length > 0) {
          message = messages.join("; ");
        }
      }
    } catch {
      // Non-JSON error response; retain default message
    }
    throw new ApiError(response.status, message, fieldErrors);
  }

  return (await response.json()) as T;
}

export function login(username: string, password: string): Promise<User> {
  return request<User>("/api/auth/login", {
    method: "POST",
    body: JSON.stringify({ username, password }),
  });
}

export function logout(): Promise<{ message: string }> {
  return request<{ message: string }>("/api/auth/logout", {
    method: "POST",
  });
}

export function fetchMe(): Promise<User> {
  return request<User>("/api/me");
}

export function fetchTopics(): Promise<Topic[]> {
  return request<Topic[]>("/api/topics");
}

export function fetchMyQuestions(page = 1, pageSize = 20): Promise<PaginatedQuestions> {
  const params = new URLSearchParams({
    page: String(page),
    page_size: String(pageSize),
  });
  return request<PaginatedQuestions>(`/api/questions/mine?${params.toString()}`);
}

export function fetchQuestion(questionId: number): Promise<Question> {
  return request<Question>(`/api/questions/${questionId}`);
}

export function createQuestion(payload: QuestionPayload): Promise<Question> {
  return request<Question>("/api/questions", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateQuestion(questionId: number, payload: QuestionPayload): Promise<Question> {
  return request<Question>(`/api/questions/${questionId}`, {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export function fetchAdminSetters(): Promise<SetterSummary[]> {
  return request<SetterSummary[]>("/api/admin/setters");
}

export interface AdminQuestionFilters {
  topicId?: number;
  setterId?: number;
  status?: QuestionStatus;
  page?: number;
  pageSize?: number;
}

export function fetchAdminQuestions(
  filters: AdminQuestionFilters = {}
): Promise<PaginatedQuestions> {
  const params = new URLSearchParams();
  if (filters.topicId) params.set("topic_id", String(filters.topicId));
  if (filters.setterId) params.set("setter_id", String(filters.setterId));
  if (filters.status) params.set("status", filters.status);
  params.set("page", String(filters.page ?? 1));
  params.set("page_size", String(filters.pageSize ?? 20));
  return request<PaginatedQuestions>(`/api/admin/questions?${params.toString()}`);
}

export function fetchAdminQuestionDetail(questionId: number): Promise<Question> {
  return request<Question>(`/api/admin/questions/${questionId}`);
}

export function approveQuestion(questionId: number): Promise<Question> {
  return request<Question>(`/api/admin/questions/${questionId}/approve`, {
    method: "POST",
  });
}

export function rejectQuestion(questionId: number, reason: string): Promise<Question> {
  return request<Question>(`/api/admin/questions/${questionId}/reject`, {
    method: "POST",
    body: JSON.stringify({ reason }),
  });
}

export function generatePaper(seed?: number): Promise<PaperDetail> {
  return request<PaperDetail>("/api/admin/papers/generate", {
    method: "POST",
    body: JSON.stringify(seed !== undefined ? { seed } : {}),
  });
}

export function fetchPapers(): Promise<PaperSummary[]> {
  return request<PaperSummary[]>("/api/admin/papers");
}

export function fetchPaperDetail(paperId: number): Promise<PaperDetail> {
  return request<PaperDetail>(`/api/admin/papers/${paperId}`);
}

export function verifyPaper(paperId: number): Promise<PaperVerifyResult> {
  return request<PaperVerifyResult>(`/api/admin/papers/${paperId}/verify`, {
    method: "POST",
  });
}
