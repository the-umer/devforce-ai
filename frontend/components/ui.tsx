"use client";

import Link from "next/link";
import { type ButtonHTMLAttributes, type ReactNode, useState } from "react";
import { useApi } from "@/lib/api";
import { words } from "@/lib/format";
import type { Project } from "@/lib/types";

export const field = "w-full rounded-md border border-line bg-card px-3 py-2 placeholder:text-soft disabled:opacity-60";

export function Button({ tone = "plain", className = "", ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & { tone?: "main" | "plain" | "danger" }) {
  const tones = {
    main: "bg-accent text-accent-ink border-transparent hover:opacity-90",
    plain: "bg-card border-line hover:border-soft",
    danger: "bg-card border-line text-bad hover:border-bad",
  };
  return <button type="button" className={`inline-flex items-center justify-center gap-2 rounded-md border px-3 py-1.5 font-medium disabled:cursor-not-allowed disabled:opacity-50 ${tones[tone]} ${className}`} {...rest} />;
}

export function Page({ title, about, actions, children }: { title: ReactNode; about?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  return (
    <div className="mx-auto max-w-6xl space-y-6 px-4 py-6 sm:px-8 sm:py-8">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
          {about && <div className="mt-1 text-soft">{about}</div>}
        </div>
        {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
      </header>
      {children}
    </div>
  );
}

export function Card({ title, actions, children, className = "" }: { title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={`rounded-lg border border-line bg-card ${className}`}>
      {title && (
        <div className="flex items-center justify-between gap-3 border-b border-line px-4 py-3">
          <h2 className="font-semibold">{title}</h2>
          {actions}
        </div>
      )}
      <div className="p-4">{children}</div>
    </section>
  );
}

const TONES: Record<string, string> = {
  completed: "text-good", passed: "text-good", approved: "text-good", succeeded: "text-good",
  failed: "text-bad", rejected: "text-bad", critical: "text-bad", major: "text-bad", cancelled: "text-soft", withdrawn: "text-soft",
  blocked: "text-warn", awaiting_approval: "text-warn", awaiting_signoff: "text-warn", paused: "text-warn", pending: "text-warn",
  not_executed: "text-warn", changes_requested: "text-warn", minor: "text-warn",
  in_progress: "text-accent", planning: "text-accent", under_review: "text-accent", testing: "text-accent", assigned: "text-accent",
};

/** The word always carries the meaning; the colour only helps to scan. */
export function Badge({ value, label }: { value: string; label?: string }) {
  return (
    <span className={`inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap text-xs font-medium ${TONES[value] ?? "text-soft"}`}>
      <span className="size-1.5 rounded-full bg-current" aria-hidden />
      {label ?? words(value)}
    </span>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="py-6 text-center text-soft">{children}</p>;
}

export function Problem({ error }: { error?: { message: string } | string | null }) {
  if (!error) return null;
  return <p role="alert" className="rounded-md border border-bad/40 px-3 py-2 text-bad">{typeof error === "string" ? error : error.message}</p>;
}

export function Loading({ of }: { of: { data?: unknown; error?: { message: string } } }) {
  if (of.error) return <Problem error={of.error} />;
  return of.data === undefined ? <Empty>Loading</Empty> : null;
}

/** Runs an action, shows its error, and prevents a second click while it runs. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
      return true;
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : String(problem));
      return false;
    } finally {
      setBusy(false);
    }
  };
  return { busy, error, run };
}

export function ProjectFilter({ value, onChange }: { value: string; onChange: (id: string) => void }) {
  const { data } = useApi<Project[]>("/projects");
  return (
    <select aria-label="Project" className={`${field} w-auto max-w-64`} value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">All projects</option>
      {data?.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
    </select>
  );
}

export function Code({ children }: { children: string }) {
  return <pre className="max-h-96 overflow-auto rounded-md bg-ink/5 p-3 text-xs leading-relaxed whitespace-pre-wrap break-words">{children}</pre>;
}

export function TaskLink({ id, children }: { id: string; children: ReactNode }) {
  return <Link href={`/tasks/${id}`} className="font-medium hover:underline">{children}</Link>;
}
