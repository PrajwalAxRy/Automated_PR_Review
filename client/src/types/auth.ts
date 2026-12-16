/** Mirrors `GitHubUser` in server/models/schemas.py — keep the two in sync. */
export interface GitHubUser {
  login: string;
  id: number;
  name: string | null;
  avatar_url: string | null;
  html_url: string | null;
}
