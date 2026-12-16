"use client";

import { useState } from "react";

import { TONE_LABELS, type ReviewTone } from "@/types/review";

interface Props {
  onSubmit: (prUrl: string, tone: ReviewTone) => void;
  loading: boolean;
}

const TONE_HINTS: Record<ReviewTone, string> = {
  strict: "Production bar — flags anything that would block a merge.",
  junior_friendly: "Same bar, but explains the reasoning behind each comment.",
  security_focused: "Prioritises injection, authz, secrets and unsafe input.",
};

export default function PRForm({ onSubmit, loading }: Props) {
  const [value, setValue] = useState("");
  const [tone, setTone] = useState<ReviewTone>("strict");

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        const trimmed = value.trim();
        if (trimmed && !loading) onSubmit(trimmed, tone);
      }}
      className="space-y-3"
    >
      <div className="space-y-2">
        <label
          htmlFor="pr-url"
          className="block text-xs font-medium text-neutral-500 dark:text-neutral-400"
        >
          Pull request URL
        </label>
        <div className="flex gap-2">
          <input
            id="pr-url"
            type="url"
            required
            value={value}
            onChange={(event) => setValue(event.target.value)}
            placeholder="https://github.com/owner/repo/pull/123"
            disabled={loading}
            className="min-w-0 flex-1 rounded-md border border-neutral-300 px-3 py-2 text-sm outline-none placeholder:text-neutral-400 focus:border-neutral-500 disabled:opacity-60 dark:border-neutral-700 dark:bg-neutral-900 dark:focus:border-neutral-500"
          />
          <button
            type="submit"
            disabled={loading || !value.trim()}
            className="shrink-0 rounded-md bg-neutral-900 px-4 py-2 text-sm font-medium text-white transition-colors hover:bg-neutral-700 disabled:opacity-50 dark:bg-white dark:text-neutral-900 dark:hover:bg-neutral-200"
          >
            {loading ? "Reviewing…" : "Review"}
          </button>
        </div>
      </div>

      <div className="space-y-1">
        <label
          htmlFor="tone"
          className="block text-xs font-medium text-neutral-500 dark:text-neutral-400"
        >
          Review tone
        </label>
        <select
          id="tone"
          value={tone}
          onChange={(event) => setTone(event.target.value as ReviewTone)}
          disabled={loading}
          className="w-full rounded-md border border-neutral-300 px-3 py-2 text-sm outline-none focus:border-neutral-500 disabled:opacity-60 dark:border-neutral-700 dark:bg-neutral-900"
        >
          {(Object.keys(TONE_LABELS) as ReviewTone[]).map((key) => (
            <option key={key} value={key}>
              {TONE_LABELS[key]}
            </option>
          ))}
        </select>
        <p className="text-[11px] text-neutral-400 dark:text-neutral-500">
          {TONE_HINTS[tone]}
        </p>
      </div>
    </form>
  );
}
