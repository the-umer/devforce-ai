"use client";

import useSWR, { type SWRConfiguration } from "swr";
import type { Agent } from "./types";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export async function api<T>(path: string, options: { method?: string; body?: unknown } = {}): Promise<T> {
  let reply: Response;
  try {
    reply = await fetch(`/api/v1${path}`, {
      method: options.method ?? "GET",
      headers: options.body === undefined ? undefined : { "Content-Type": "application/json" },
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
    });
  } catch {
    throw new ApiError(0, "The server cannot be reached.");
  }
  if (reply.status === 401 && !location.pathname.startsWith("/login")) location.assign("/login");
  const type = reply.headers.get("content-type") ?? "";
  const data = reply.status === 204 ? null : type.includes("json") ? await reply.json() : await reply.text();
  if (!reply.ok) throw new ApiError(reply.status, explain(data));
  return data as T;
}

function explain(data: unknown): string {
  const detail = (data as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail.map((d: { loc: string[]; msg: string }) => `${d.loc.at(-1)}: ${d.msg.replace(/^Value error, /, "")}`).join(". ");
  }
  return "Something went wrong on the server.";
}

export function useApi<T>(path: string | null, options?: SWRConfiguration) {
  return useSWR<T, ApiError>(path, api, { keepPreviousData: true, ...options });
}

/** Turns an agent's permanent key into the name that the owner chose. */
export function useAgentName(): (key: string) => string {
  const { data } = useApi<Agent[]>("/agents", { revalidateOnFocus: false });
  return (key) => (key === "owner" ? "You" : key === "platform" ? "Platform" : (data?.find((a) => a.key === key)?.display_name ?? key.replaceAll("_", " ")));
}
