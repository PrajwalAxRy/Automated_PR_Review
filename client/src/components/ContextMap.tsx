"use client";

import { buildFileTree, type TreeNode } from "@/lib/fileTree";
import type { PRAnalysis } from "@/types/review";

const CHANGE_STYLES: Record<string, string> = {
  added: "text-emerald-600 dark:text-emerald-400",
  modified: "text-amber-600 dark:text-amber-400",
  removed: "text-red-600 dark:text-red-400",
  renamed: "text-blue-600 dark:text-blue-400",
};

const CHANGE_MARKS: Record<string, string> = {
  added: "+",
  modified: "~",
  removed: "−",
  renamed: "→",
};

const SKIP_LABELS: Record<string, string> = {
  binary: "binary — no context",
  removed: "deleted — no context",
  too_large: "too large for context",
  budget_exhausted: "over context budget",
  not_found: "no base version",
  fetch_failed: "context fetch failed",
};

export default function ContextMap({ analysis }: { analysis: PRAnalysis }) {
  const overview = analysis.review?.files_changed_overview ?? [];

  // Fall back to the raw diff list if the model omitted the overview.
  const entries =
    overview.length > 0
      ? overview
      : analysis.files.map((file) => ({
          path: file.path,
          change_type: file.change_type,
          description: `+${file.additions} / −${file.deletions}`,
        }));

  const tree = buildFileTree({
    overview: entries,
    contextPaths: new Set(analysis.context_neighborhood.map((c) => c.path)),
    skipReasons: new Map(
      analysis.skipped_context.map((s) => [s.path, s.reason]),
    ),
  });

  return (
    <section>
      <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-neutral-500 dark:text-neutral-400">
        Context map
      </h2>
      <ul className="space-y-0.5 font-mono text-xs">
        {tree.map((node) => (
          <TreeNodeView key={node.path} node={node} depth={0} />
        ))}
      </ul>
    </section>
  );
}

function TreeNodeView({ node, depth }: { node: TreeNode; depth: number }) {
  const indent = { paddingLeft: `${depth * 14}px` };

  if (node.kind === "dir") {
    return (
      <li>
        <div
          style={indent}
          className="py-0.5 text-neutral-500 dark:text-neutral-400"
        >
          {node.name}/
        </div>
        <ul className="space-y-0.5">
          {node.children.map((child) => (
            <TreeNodeView key={child.path} node={child} depth={depth + 1} />
          ))}
        </ul>
      </li>
    );
  }

  const colour =
    CHANGE_STYLES[node.changeType] ?? "text-neutral-600 dark:text-neutral-300";
  const mark = CHANGE_MARKS[node.changeType] ?? "•";

  return (
    <li style={indent} className="py-0.5">
      <div className="flex items-baseline gap-1.5">
        <span className={`${colour} w-3 shrink-0`} aria-hidden="true">
          {mark}
        </span>
        <span className="break-all text-neutral-800 dark:text-neutral-100">
          {node.name}
        </span>
        <span className="sr-only">{node.changeType}</span>
        {node.skipReason && (
          <span
            className="shrink-0 text-[10px] text-neutral-400 dark:text-neutral-500"
            title={`Claude reviewed this from the diff alone: ${node.skipReason}`}
          >
            {SKIP_LABELS[node.skipReason] ?? node.skipReason}
          </span>
        )}
      </div>
      {node.description && (
        <p
          className="pl-[18px] font-sans text-[11px] leading-snug text-neutral-500 dark:text-neutral-400"
          style={{ paddingLeft: "18px" }}
        >
          {node.description}
        </p>
      )}
    </li>
  );
}
