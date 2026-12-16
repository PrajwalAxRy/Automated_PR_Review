/** Mirrors server/models/schemas.py — keep the two in sync by hand. */

export type ChangeType =
  | "added"
  | "modified"
  | "removed"
  | "renamed"
  | "copied"
  | "changed"
  | "unchanged";

export type RiskType =
  | "security"
  | "logic"
  | "performance"
  | "style"
  | "testing"
  | "maintainability";

export type SkipReason =
  | "binary"
  | "removed"
  | "too_large"
  | "budget_exhausted"
  | "not_found"
  | "fetch_failed";

export interface PRMetadata {
  owner: string;
  repo: string;
  number: number;
  title: string;
  body: string | null;
  author: string | null;
  state: string;
  draft: boolean;
  html_url: string | null;
  base_ref: string | null;
  base_sha: string;
  head_sha: string;
}

export interface ChangedFile {
  path: string;
  change_type: ChangeType;
  additions: number;
  deletions: number;
  changes: number;
  previous_path: string | null;
  patch: string | null;
}

export interface ContextFile {
  path: string;
  content: string;
  size: number;
}

export interface SkippedFile {
  path: string;
  reason: SkipReason;
}

export interface FileOverview {
  path: string;
  change_type: string;
  description: string;
}

export interface ReviewComment {
  file: string;
  line: number;
  risk_type: RiskType;
  comment: string;
}

export interface ReviewPayload {
  summary: string;
  files_changed_overview: FileOverview[];
  review_comments: ReviewComment[];
}

export interface PRAnalysis {
  pr: PRMetadata;
  files: ChangedFile[];
  context_neighborhood: ContextFile[];
  skipped_context: SkippedFile[];
  review: ReviewPayload | null;
}

export type ReviewTone = "strict" | "junior_friendly" | "security_focused";

export const TONE_LABELS: Record<ReviewTone, string> = {
  strict: "Strict",
  junior_friendly: "Junior-friendly",
  security_focused: "Security-focused",
};

export interface PostCommentResponse {
  id: number;
  html_url: string | null;
  file: string;
  line: number;
}
