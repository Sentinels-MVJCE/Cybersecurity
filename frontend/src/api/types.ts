export type UserRole = "SETTER" | "ADMIN";
export type Difficulty = "EASY" | "MEDIUM" | "HARD";
export type QuestionStatus = "PENDING" | "APPROVED" | "REJECTED";
export type CorrectOption = "A" | "B" | "C" | "D";
export type DistributionStatus = "SEALED" | "RELEASED" | "REVOKED";
export type KeySessionStatus = "OPEN" | "AUTHORIZED" | "RELEASED" | "EXPIRED";

export interface User {
  username: string;
  role: UserRole;
  is_active: boolean;
  created_at: string;
}

export interface Topic {
  id: number;
  name: string;
  is_active: boolean;
}

export interface TopicAdmin {
  id: number;
  name: string;
  is_active: boolean;
  question_count: number;
  created_by_username: string | null;
  created_at: string;
}

export interface SetterSummary {
  username: string;
  is_active: boolean;
  created_at: string;
}

export interface SetterQuestion {
  public_id: string;
  topic_id: number;
  topic_name: string;
  difficulty: Difficulty;
  text: string;
  option_a: string;
  option_b: string;
  option_c: string;
  option_d: string;
  correct_option: CorrectOption;
  status: QuestionStatus;
  rejection_reason: string | null;
  created_at: string;
  updated_at: string;
}

export interface PaginatedSetterQuestions {
  items: SetterQuestion[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface Question {
  id: number;
  public_id: string;
  setter_username: string;
  topic_id: number;
  topic_name: string;
  difficulty: Difficulty;
  text: string;
  option_a: string;
  option_b: string;
  option_c: string;
  option_d: string;
  correct_option: CorrectOption;
  status: QuestionStatus;
  normalized_hash: string;
  reviewer_username: string | null;
  reviewed_at: string | null;
  rejection_reason: string | null;
  created_at: string;
  updated_at: string;
}

export interface PaginatedQuestions {
  items: Question[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

export interface QuestionPayload {
  topic_id: number;
  difficulty: Difficulty;
  text: string;
  option_a: string;
  option_b: string;
  option_c: string;
  option_d: string;
  correct_option: CorrectOption;
}

export interface PaperQuestionItem {
  position: number;
  question: Question;
}

export interface PaperSummary {
  id: number;
  creator_username: string;
  created_at: string;
  random_seed: number;
  fingerprint_sha256: string;
  question_count: number;
}

export interface PaperDetail {
  id: number;
  creator_username: string;
  created_at: string;
  random_seed: number;
  manifest_json: string;
  fingerprint_sha256: string;
  questions: PaperQuestionItem[];
}

export interface PaperVerifyResult {
  paper_id: number;
  valid: boolean;
  stored_fingerprint: string;
  computed_fingerprint_from_manifest: string;
  computed_fingerprint_from_rows: string;
  manifest_matches_rows: boolean;
  reason: string | null;
}

export interface ExamCentre {
  code: string;
  name: string;
  location: string;
  is_active: boolean;
  created_at: string;
}

export interface PaperDistribution {
  distribution_uid: string;
  paper_id: number;
  centre_code: string;
  centre_name: string;
  status: DistributionStatus;
  watermark_sha256: string;
  created_by_username: string;
  released_by_username: string | null;
  created_at: string;
  released_at: string | null;
  active_session_uid: string | null;
  shares_collected: number;
  required_threshold: number;
  total_custodians: number;
}

export interface KeyCustodianRoster {
  initialized: boolean;
  threshold: number;
  total_shares: number;
  custodians: Array<{ username: string; is_active: boolean }>;
}

export interface KeyReleaseSession {
  session_uid: string;
  distribution_uid: string;
  paper_id: number;
  centre_code: string;
  status: KeySessionStatus;
  required_threshold: number;
  total_custodians: number;
  shares_collected: number;
  threshold_reached: boolean;
  contributed_by: string[];
  current_user_is_custodian: boolean;
  current_user_has_contributed: boolean;
  initiated_by_username: string;
  created_at: string;
  authorized_at: string | null;
  released_at: string | null;
}

export interface ReconstructReleaseResult {
  session_uid: string;
  distribution_uid: string;
  status: DistributionStatus;
  paper_id: number;
  centre_code: string;
  watermark_sha256: string;
  verified_manifest_sha256: string;
  question_count: number;
}

export interface AuditLogEntry {
  event_type: string;
  actor_username: string;
  target_type: string;
  target_ref: string;
  details_json: string;
  prev_hash: string;
  event_hash: string;
  created_at: string;
}

export interface PaginatedAuditLogs {
  items: AuditLogEntry[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
  chain_valid: boolean;
}
