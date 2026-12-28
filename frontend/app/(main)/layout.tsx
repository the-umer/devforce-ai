"use client";

import type { ReactNode } from "react";
import { LiveUpdates } from "@/components/live";
import { Shell } from "@/components/shell";
import { useApi } from "@/lib/api";
import type { User } from "@/lib/types";

export default function MainLayout({ children }: { children: ReactNode }) {
  // Without a session, the first answer is 401 and the browser goes to the sign-in page.
  const { data, error } = useApi<User>("/auth/me");
  if (!data) return <p className="p-8 text-soft" role="status">{error && error.status !== 401 ? error.message : "Loading"}</p>;
  return (
    <LiveUpdates>
      <Shell>{children}</Shell>
    </LiveUpdates>
  );
}
