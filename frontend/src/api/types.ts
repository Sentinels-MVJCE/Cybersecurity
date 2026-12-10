export type UserRole = "SETTER" | "ADMIN";
export type Difficulty = "EASY" | "MEDIUM" | "HARD";
export type QuestionStatus = "PENDING" | "APPROVED" | "REJECTED";
export type CorrectOption = "A" | "B" | "C" | "D";

export interface User {
  id: number;
  username: string;
  role: UserRole;
  created_at: string;
}

export interface Topic {
  id: number;
  name: string;
}

export interface SetterSummary {
  id: number;
  username: string;
}

export interface Question {
  id: number;
  setter_id: number;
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
  reviewed_by: number | null;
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
  created_by: number;
  creator_username: string;
  created_at: string;
  random_seed: number;
  fingerprint_sha256: string;
  question_count: number;
}

export interface PaperDetail {
  id: number;
  created_by: number;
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
