"use client";

import Image from "next/image";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import ContextMap from "@/components/ContextMap";
import PRForm from "@/components/PRForm";
import ReviewCommentCard from "@/components/ReviewCommentCard";
import { ApiError, apiFetch } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { PRAnalysis, ReviewTone } from "@/types/review";

export default function DashboardPage() {
  const router = useRouter();
  const { status, user, error, logout } = useAuth();

  const [analysis, setAnalysis] = useState<PRAnalysis | null>(null);
  const [loading, setLoading] = useState(false);
  const [analysisError, setAnalysisError] = useState<string | null>(null);
  // Remembered so posted comments target the PR that was actually reviewed,
  // not whatever is currently typed in the form.
  const [reviewedUrl, setReviewedUrl] = useState<string | null>(null);

  useEffect(() => {
    if (status === "anonymous") router.replace("/login");
  }, [status, router]);

  async function analyze(prUrl: string, tone: ReviewTone) {
    setLoading(true);
    setAnalysisError(null);
    setAnalysis(null);
    try {
      const result = await apiFetch<PRAnalysis>("/pr/analyze", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pr_url: prUrl, tone }),
      });
      setAnalysis(result);
      setReviewedUrl(prUrl);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        router.replace("/login");
        return;
      }
      setAnalysisError(
        err instanceof Error ? err.message : "Something went wrong",
      );
    } finally {
      setLoading(false);
    }
  }

  if (status === "loading" || status === "anonymous") {
    return (
      <main className="flex min-h-screen items-center justify-center">
        <p className="text-sm text-neutral-500">Loading…</p>
      </main>
    );
  }

  if (status === "error") {
    return (
      <main className="flex min-h-screen flex-col items-center justify-center gap-3 px-6 text-center">
        <p className="text-sm text-red-600 dark:text-red-400">{error}</p>
        <p className="text-sm text-neutral-500">
          Is the API server running on port 8000?
        </p>
      </main>
    );
  }

  const comments = analysis?.review?.review_comments ?? [];

  return (
    <div className="flex min-h-screen flex-col">
      <header className="flex shrink-0 items-center justify-between border-b border-neutral-200 px-6 py-4 dark:border-neutral-800">
        <h1 className="text-sm font-semibold tracking-tight">
          PR Review Assistant
        </h1>
        <div className="flex items-center gap-3">
          {user.avatar_url && (
            <Image
              src={user.avatar_url}
              alt=""
              className="rounded-full"
              width={28}
              height={28}
            />
          )}
          <span className="text-sm text-neutral-600 dark:text-neutral-300">
            {user.name ?? user.login}
          </span>
          <button
            onClick={() => logout().then(() => router.replace("/login"))}
            className="rounded-md border border-neutral-300 px-2.5 py-1 text-xs font-medium transition-colors hover:bg-neutral-100 dark:border-neutral-700 dark:hover:bg-neutral-800"
          >
            Log out
          </button>
        </div>
      </header>

      {/* Single column on narrow screens; split pane from lg up. */}
      <div className="grid flex-1 grid-cols-1 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <section className="space-y-6 border-neutral-200 p-6 lg:border-r dark:border-neutral-800">
          <PRForm onSubmit={analyze} loading={loading} />

          {analysisError && (
            <p className="rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700 dark:border-red-900 dark:bg-red-950 dark:text-red-300">
              {analysisError}
            </p>
          )}

          {loading && <LeftSkeleton />}

          {analysis && !loading && (
            <>
              <PRHeader analysis={analysis} />
              {analysis.review && (
                <section>
                  <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-neutral-500 dark:text-neutral-400">
                    Summary
                  </h2>
                  <p className="text-sm leading-relaxed text-neutral-800 dark:text-neutral-200">
                    {analysis.review.summary}
                  </p>
                </section>
              )}
              <ContextMap analysis={analysis} />
            </>
          )}

          {!analysis && !loading && !analysisError && (
            <p className="text-sm text-neutral-500 dark:text-neutral-400">
              Paste a pull request URL to get a review.
            </p>
          )}
        </section>

        <section className="space-y-3 p-6">
          <h2 className="text-xs font-semibold uppercase tracking-wide text-neutral-500 dark:text-neutral-400">
            Review comments
            {comments.length > 0 && (
              <span className="ml-1.5 font-normal normal-case tracking-normal text-neutral-400">
                ({comments.length})
              </span>
            )}
          </h2>

          {loading && <RightSkeleton />}

          {!loading &&
            comments.map((comment, index) => (
              <ReviewCommentCard
                key={`${reviewedUrl}:${comment.file}:${comment.line}:${index}`}
                comment={comment}
                prUrl={reviewedUrl ?? ""}
              />
            ))}

          {!loading && analysis && comments.length === 0 && (
            <p className="text-sm text-neutral-500 dark:text-neutral-400">
              No issues flagged — Claude found nothing worth commenting on.
            </p>
          )}

          {!loading && !analysis && (
            <p className="text-sm text-neutral-500 dark:text-neutral-400">
              Comments appear here once a review finishes.
            </p>
          )}
        </section>
      </div>
    </div>
  );
}

function PRHeader({ analysis }: { analysis: PRAnalysis }) {
  const { pr } = analysis;
  return (
    <div className="border-b border-neutral-200 pb-4 dark:border-neutral-800">
      <a
        href={pr.html_url ?? "#"}
        target="_blank"
        rel="noreferrer"
        className="text-sm font-medium underline-offset-2 hover:underline"
      >
        {pr.title}
      </a>
      <p className="mt-1 font-mono text-xs text-neutral-500 dark:text-neutral-400">
        {pr.owner}/{pr.repo} #{pr.number} · {pr.author ?? "unknown"} ·{" "}
        {analysis.files.length} file{analysis.files.length === 1 ? "" : "s"}
      </p>
    </div>
  );
}

function LeftSkeleton() {
  return (
    <div className="animate-pulse space-y-3" aria-hidden="true">
      <div className="h-4 w-2/3 rounded bg-neutral-200 dark:bg-neutral-800" />
      <div className="h-3 w-full rounded bg-neutral-200 dark:bg-neutral-800" />
      <div className="h-3 w-5/6 rounded bg-neutral-200 dark:bg-neutral-800" />
      <div className="h-3 w-1/2 rounded bg-neutral-200 dark:bg-neutral-800" />
    </div>
  );
}

function RightSkeleton() {
  return (
    <div className="space-y-3" aria-hidden="true">
      {[0, 1, 2].map((i) => (
        <div
          key={i}
          className="animate-pulse space-y-2 rounded-lg border border-neutral-200 p-3 dark:border-neutral-800"
        >
          <div className="h-3 w-1/3 rounded bg-neutral-200 dark:bg-neutral-800" />
          <div className="h-3 w-full rounded bg-neutral-200 dark:bg-neutral-800" />
          <div className="h-3 w-4/5 rounded bg-neutral-200 dark:bg-neutral-800" />
        </div>
      ))}
    </div>
  );
}
