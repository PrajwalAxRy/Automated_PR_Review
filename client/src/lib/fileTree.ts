import type { ChangeType, FileOverview } from "@/types/review";

export interface TreeFile {
  kind: "file";
  name: string;
  path: string;
  changeType: ChangeType | string;
  description: string;
  hasContext: boolean;
  skipReason: string | null;
}

export interface TreeDir {
  kind: "dir";
  name: string;
  path: string;
  children: TreeNode[];
}

export type TreeNode = TreeDir | TreeFile;

interface BuildArgs {
  overview: FileOverview[];
  contextPaths: Set<string>;
  skipReasons: Map<string, string>;
}

/**
 * Group flat file paths into a directory tree.
 *
 * Directories with a single child directory are collapsed into one node
 * ("src/app/components" rather than three levels of near-empty nesting).
 */
export function buildFileTree({
  overview,
  contextPaths,
  skipReasons,
}: BuildArgs): TreeNode[] {
  const root: TreeDir = { kind: "dir", name: "", path: "", children: [] };

  for (const entry of overview) {
    const segments = entry.path.split("/").filter(Boolean);
    if (segments.length === 0) continue;

    const fileName = segments.pop() as string;
    let cursor = root;

    for (const segment of segments) {
      const dirPath = cursor.path ? `${cursor.path}/${segment}` : segment;
      let next = cursor.children.find(
        (child): child is TreeDir =>
          child.kind === "dir" && child.name === segment,
      );
      if (!next) {
        next = { kind: "dir", name: segment, path: dirPath, children: [] };
        cursor.children.push(next);
      }
      cursor = next;
    }

    cursor.children.push({
      kind: "file",
      name: fileName,
      path: entry.path,
      changeType: entry.change_type,
      description: entry.description,
      hasContext: contextPaths.has(entry.path),
      skipReason: skipReasons.get(entry.path) ?? null,
    });
  }

  return sortAndCollapse(root).children;
}

function sortAndCollapse(dir: TreeDir): TreeDir {
  const children = dir.children.map((child) =>
    child.kind === "dir" ? sortAndCollapse(child) : child,
  );

  children.sort((a, b) => {
    if (a.kind !== b.kind) return a.kind === "dir" ? -1 : 1;
    return a.name.localeCompare(b.name);
  });

  // A directory holding exactly one directory folds into its child.
  if (children.length === 1 && children[0].kind === "dir" && dir.name) {
    const only = children[0];
    return {
      kind: "dir",
      name: `${dir.name}/${only.name}`,
      path: only.path,
      children: only.children,
    };
  }

  return { ...dir, children };
}
