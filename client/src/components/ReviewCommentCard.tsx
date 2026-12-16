"use client";

import { useState } from "react";

import { ApiError, apiFetch } from "@/lib/api";
import type {
  PostCommentResponse,
  ReviewComment,
  RiskType,
} from "@/types/review";

const RISK_STYLES: Record<RiskType, string> = {
  security:
    "bg-red-50 text-red-700 ring-red-600/20 dark:bg-red-950 dark:text-red-300 dark:ring-red-400/20",
  logic:
    "bg-amber-50 text-amber-800 ring-amber-600/20 dark:bg-amber-950 dark:text-amber-300 dark:ring-amber-400/20",
  performance:
    "bg-violet-50 text-violet-700 ring-violet-600/20 dark:bg-violet-950 dark:text-violet-300 dark:ring-violet-400/20",
  testing:
    "bg-sky-50 text-sky-700 ring-sky-600/20 dark:bg-sky-950 dark:text-sky-300 dark:ring-sky-400/20",
  maintainability:
    "bg-teal-50 text-teal-700 ring-teal-600/20 dark:bg-teal-950 dark:text-teal-300 dark:ring-teal-400/20",
  style:
    "bg-neutral-100 text-neutral-700 ring-neutral-500/20 dark:bg-neutral-800 dark:text-neutral-300 dark:ring-neutral-400/20",
};

type PostState =
  | { status: "idle" }
  | { status: "posting" }
  | { status: "posted"; url: string | null }
  | { status: "failed"; message: string };

interface Props {
  comment: ReviewComment;
  prUrl: string;
}

export default function ReviewCommentCard({ comment, prUrl }: Props) {
  const [text, setText] = useState(comment.comment);
  const [state, setState] = useState<PostState>({ status: "idle" });

  const risk = RISK_STYLES[comment.risk_type] ?? RISK_STYLES.style;
  const posted = state.status === "posted";
  const posting = state.status === "posting";

  async function post() {
    setState({ status: "posting" });
    try {
      const result = await apiFetch<PostCommentResponse>("/pr/comments", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          pr_url: prUrl,
          file: comment.file,
          line: comment.line,
          comment: text,
        }),
      });
      setState({ status: "posted", url: result.html_url });
    } catch (err) {
      setState({
        status: "failed",
        message:
          err instanceof ApiError
            ? err.message
            : "Could not post the comment — check your connection.",
      });
    }
  }

  return (
    <article className="rounded-lg border border-neutral-200 p-3 dark:border-neutral-800">
      <header className="mb-2 flex items-center justify-between gap-2">
        <span
          className="truncate font-mono text-xs text-neutral-600 dark:text-neutral-300"
          title={`${comment.file}:${comment.line}`}
        >
          {comment.file}
          <span className="text-neutral-400">:{comment.line}</span>
        </span>
        <span
          className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-medium uppercase tracking-wide ring-1 ring-inset ${risk}`}
        >
          {comment.risk_type}
        </span>
      </header>

      <textarea
        value={text}
        onChange={(event) => setText(event.target.value)}
        disabled={posting || posted}
        rows={Math.min(10, Math.max(3, Math.ceil(text.length / 60)))}
        aria-label={`Comment on ${comment.file} line ${comment.line}`}
        className="w-full resize-y rounded-md border border-neutral-200 bg-transparent p-2 text-sm leading-relaxed outline-none focus:border-neutral-400 disabled:opacity-70 dark:border-neutral-800 dark:focus:border-neutral-600"
      />

      <footer className="mt-2 flex items-center justify-between gap-2">
        {posted ? (
          <span className="text-xs text-emerald-600 dark:text-emerald-400">
            Posted to GitHub
            {state.url && (
              <>
                {" · "}
                <a
                  href={state.url}
                  target="_blank"
                  rel="noreferrer"
                  className="underline underline-offset-2"
                >
                  view
                </a>
              </>
            )}
          </span>
        ) : (
          <span className="text-xs text-red-600 dark:text-red-400">
            {state.status === "failed" ? state.message : ""}
          </span>
        )}

        {!posted && (
          <button
            onClick={post}
            disabled={posting || !text.trim()}
            className="shrink-0 rounded-md border border-neutral-300 px-2.5 py-1 text-xs font-medium transition-colors hover:bg-neutral-100 disabled:opacity-50 dark:border-neutral-700 dark:hover:bg-neutral-800"
          >
            {posting
              ? "Posting…"
              : state.status === "failed"
                ? "Retry"
                : "Approve & Post"}
          </button>
        )}
      </footer>
    </article>
  );
}
