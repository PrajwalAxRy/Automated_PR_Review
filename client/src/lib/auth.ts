"use client";

import { useCallback, useEffect, useState } from "react";

import { ApiError, apiFetch } from "@/lib/api";
import type { GitHubUser } from "@/types/auth";

export type AuthState =
  | { status: "loading"; user: null; error: null }
  | { status: "authenticated"; user: GitHubUser; error: null }
  | { status: "anonymous"; user: null; error: null }
  | { status: "error"; user: null; error: string };

export function useAuth() {
  const [state, setState] = useState<AuthState>({
    status: "loading",
    user: null,
    error: null,
  });

  useEffect(() => {
    let cancelled = false;

    apiFetch<GitHubUser>("/auth/me")
      .then((user) => {
        if (!cancelled) setState({ status: "authenticated", user, error: null });
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        if (error instanceof ApiError && error.status === 401) {
          setState({ status: "anonymous", user: null, error: null });
        } else {
          setState({
            status: "error",
            user: null,
            error:
              error instanceof Error
                ? error.message
                : "Could not reach the API server",
          });
        }
      });

    return () => {
      cancelled = true;
    };
  }, []);

  const logout = useCallback(async () => {
    await apiFetch<{ message: string }>("/auth/logout", { method: "POST" });
    setState({ status: "anonymous", user: null, error: null });
  }, []);

  return { ...state, logout };
}
