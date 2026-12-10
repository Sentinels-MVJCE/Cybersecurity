import type {
  BatchEnqueueResponse,
  BatchPaperDetail,
  ExamCentre,
  ExtendedPaperVerifyResult,
  GenerationConfig,
  GenerationConfigCreatePayload,
  JobStatusInfo,
  KeyCustodianRoster,
  KeyReleaseSession,
  PaginatedAuditLogs,
  PaginatedQuestions,
  PaginatedSetterQuestions,
  PaperBatchDetail,
  PaperBatchSummary,
  PaperDetail,
  PaperDistribution,
  PaperSummary,
  PaperVerifyResult,
  Question,
  QuestionPayload,
  QuestionStatus,
  ReconstructReleaseResult,
  SetterQuestion,
  SetterSummary,
  Topic,
  TopicAdmin,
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

export function createTopic(name: string): Promise<Topic> {
  return request<Topic>("/api/topics", {
    method: "POST",
    body: JSON.stringify({ name }),
  });
}

export function fetchMyQuestions(page = 1, pageSize = 20): Promise<PaginatedSetterQuestions> {
  const params = new URLSearchParams({
    page: String(page),
    page_size: String(pageSize),
  });
  return request<PaginatedSetterQuestions>(`/api/questions/mine?${params.toString()}`);
}

export function fetchSetterQuestion(publicId: string): Promise<SetterQuestion> {
  return request<SetterQuestion>(`/api/questions/${publicId}`);
}

export function createQuestion(payload: QuestionPayload): Promise<SetterQuestion> {
  return request<SetterQuestion>("/api/questions", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateSetterQuestion(
  publicId: string,
  payload: QuestionPayload
): Promise<SetterQuestion> {
  return request<SetterQuestion>(`/api/questions/${publicId}`, {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export function fetchAdminSetters(): Promise<SetterSummary[]> {
  return request<SetterSummary[]>("/api/admin/setters");
}

export function createSetterAccount(
  username: string,
  password: string
): Promise<SetterSummary> {
  return request<SetterSummary>("/api/admin/setters", {
    method: "POST",
    body: JSON.stringify({ username, password }),
  });
}

export function updateSetterStatus(
  username: string,
  is_active: boolean
): Promise<SetterSummary> {
  return request<SetterSummary>(`/api/admin/setters/${encodeURIComponent(username)}/status`, {
    method: "PATCH",
    body: JSON.stringify({ is_active }),
  });
}

export function fetchAdminTopics(): Promise<TopicAdmin[]> {
  return request<TopicAdmin[]>("/api/admin/topics");
}

export function adminCreateTopic(name: string): Promise<TopicAdmin> {
  return request<TopicAdmin>("/api/admin/topics", {
    method: "POST",
    body: JSON.stringify({ name }),
  });
}

export function adminUpdateTopic(
  topicId: number,
  payload: { name?: string; is_active?: boolean }
): Promise<TopicAdmin> {
  return request<TopicAdmin>(`/api/admin/topics/${topicId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export interface AdminQuestionFilters {
  topicId?: number;
  setterUsername?: string;
  status?: QuestionStatus;
  page?: number;
  pageSize?: number;
}

export function fetchAdminQuestions(
  filters: AdminQuestionFilters = {}
): Promise<PaginatedQuestions> {
  const params = new URLSearchParams();
  if (filters.topicId) params.set("topic_id", String(filters.topicId));
  if (filters.setterUsername) params.set("setter_username", filters.setterUsername);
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

export function fetchExamCentres(): Promise<ExamCentre[]> {
  return request<ExamCentre[]>("/api/admin/centres");
}

export function createExamCentre(payload: {
  code: string;
  name: string;
  location: string;
}): Promise<ExamCentre> {
  return request<ExamCentre>("/api/admin/centres", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateExamCentre(
  code: string,
  payload: { name?: string; location?: string; is_active?: boolean }
): Promise<ExamCentre> {
  return request<ExamCentre>(`/api/admin/centres/${encodeURIComponent(code)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function fetchDistributions(): Promise<PaperDistribution[]> {
  return request<PaperDistribution[]>("/api/admin/distributions");
}

export function sealPaperForCentre(
  paper_id: number,
  centre_code: string
): Promise<PaperDistribution> {
  return request<PaperDistribution>("/api/admin/distributions", {
    method: "POST",
    body: JSON.stringify({ paper_id, centre_code }),
  });
}

export function fetchKeyCustodianRoster(): Promise<KeyCustodianRoster> {
  return request<KeyCustodianRoster>("/api/admin/key-release/roster");
}

export function fetchKeyReleaseSessions(): Promise<KeyReleaseSession[]> {
  return request<KeyReleaseSession[]>("/api/admin/key-release/sessions");
}

export function openKeyReleaseSession(distribution_uid: string): Promise<KeyReleaseSession> {
  return request<KeyReleaseSession>("/api/admin/key-release/sessions", {
    method: "POST",
    body: JSON.stringify({ distribution_uid }),
  });
}

export function contributeKeyShare(
  sessionUid: string,
  share: string
): Promise<KeyReleaseSession> {
  return request<KeyReleaseSession>(
    `/api/admin/key-release/sessions/${encodeURIComponent(sessionUid)}/contribute`,
    {
      method: "POST",
      body: JSON.stringify({ share }),
    }
  );
}

export function reconstructAndRelease(
  sessionUid: string
): Promise<ReconstructReleaseResult> {
  return request<ReconstructReleaseResult>(
    `/api/admin/key-release/sessions/${encodeURIComponent(sessionUid)}/reconstruct-release`,
    {
      method: "POST",
    }
  );
}

export function fetchAuditLogs(page = 1, pageSize = 25): Promise<PaginatedAuditLogs> {
  const params = new URLSearchParams({
    page: String(page),
    page_size: String(pageSize),
  });
  return request<PaginatedAuditLogs>(`/api/admin/audit-logs?${params.toString()}`);
}

export function fetchGenerationConfigs(): Promise<GenerationConfig[]> {
  return request<GenerationConfig[]>("/api/admin/generation-configs");
}

export function createGenerationConfig(
  payload: GenerationConfigCreatePayload
): Promise<GenerationConfig> {
  return request<GenerationConfig>("/api/admin/generation-configs", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function startBatchGeneration(
  config_public_id: string,
  seed?: number
): Promise<BatchEnqueueResponse> {
  return request<BatchEnqueueResponse>("/api/admin/batches/generate", {
    method: "POST",
    body: JSON.stringify({
      config_public_id,
      ...(seed !== undefined ? { seed } : {}),
    }),
  });
}

export function fetchGenerationJobs(): Promise<JobStatusInfo[]> {
  return request<JobStatusInfo[]>("/api/admin/jobs");
}

export function fetchJobStatus(jobPublicId: string): Promise<JobStatusInfo> {
  return request<JobStatusInfo>(
    `/api/admin/jobs/${encodeURIComponent(jobPublicId)}`
  );
}

export function cancelGenerationJob(jobPublicId: string): Promise<JobStatusInfo> {
  return request<JobStatusInfo>(
    `/api/admin/jobs/${encodeURIComponent(jobPublicId)}/cancel`,
    { method: "POST" }
  );
}

export function fetchPaperBatches(): Promise<PaperBatchSummary[]> {
  return request<PaperBatchSummary[]>("/api/admin/batches");
}

export function fetchPaperBatchDetail(
  batchPublicId: string
): Promise<PaperBatchDetail> {
  return request<PaperBatchDetail>(
    `/api/admin/batches/${encodeURIComponent(batchPublicId)}`
  );
}

export function fetchBatchPaperDetail(
  paperPublicId: string
): Promise<BatchPaperDetail> {
  return request<BatchPaperDetail>(
    `/api/admin/batch-papers/${encodeURIComponent(paperPublicId)}`
  );
}

export function verifyBatchPaper(
  paperPublicId: string
): Promise<ExtendedPaperVerifyResult> {
  return request<ExtendedPaperVerifyResult>(
    `/api/admin/batch-papers/${encodeURIComponent(paperPublicId)}/verify`,
    { method: "POST" }
  );
}
