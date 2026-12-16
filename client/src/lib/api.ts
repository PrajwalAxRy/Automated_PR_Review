/**
 * Base URL of the FastAPI backend. Every call must send credentials so the
 * HTTP-only `gh_session` cookie rides along (client :3000 -> api :8000 is
 * cross-origin but same-site, so the SameSite=Lax cookie is still sent).
 */
export const API_URL =
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export async function apiFetch<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const response = await fetch(`${API_URL}${path}`, {
    ...init,
    credentials: "include",
    headers: { Accept: "application/json", ...init.headers },
  });

  if (!response.ok) {
    const detail = await response
      .json()
      .then((body) => body?.detail)
      .catch(() => null);
    throw new ApiError(response.status, detail ?? response.statusText);
  }

  return response.json() as Promise<T>;
}

/** Full URL of the backend endpoint that starts the GitHub OAuth flow. */
export const loginUrl = () => `${API_URL}/auth/github/login`;
