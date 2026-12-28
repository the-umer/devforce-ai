"use client";

import { Activity, Bell, Bot, Brain, FlaskConical, FolderKanban, LayoutDashboard, ListTodo, Menu, MessagesSquare, ScanSearch, Settings, X } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { type ReactNode, useState } from "react";
import { api, useApi } from "@/lib/api";
import { when } from "@/lib/format";
import type { Metrics, Notification } from "@/lib/types";
import { useLive } from "./live";

const SECTIONS = [
  ["/", "Overview", LayoutDashboard], ["/projects", "Projects", FolderKanban], ["/agents", "Agents", Bot], ["/tasks", "Tasks", ListTodo],
  ["/activity", "Activity logs", Activity], ["/messages", "Agent communication", MessagesSquare], ["/reviews", "Code reviews", ScanSearch],
  ["/tests", "Testing reports", FlaskConical], ["/memory", "Project memory", Brain], ["/settings", "Settings", Settings],
] as const;

export function Shell({ children }: { children: ReactNode }) {
  const path = usePathname();
  const live = useLive();
  const [open, setOpen] = useState(false);
  const { data: metrics } = useApi<Metrics>("/metrics");
  return (
    <div className="min-h-dvh lg:grid lg:grid-cols-[15rem_1fr]">
      <aside className="border-line bg-card lg:sticky lg:top-0 lg:h-dvh lg:border-r">
        <div className="flex items-center justify-between border-b border-line px-4 py-3 lg:border-0 lg:py-5">
          <Link href="/" className="font-semibold tracking-tight">DevForce AI</Link>
          <div className="flex items-center gap-1">
            <Notifications />
            <button type="button" className="p-1.5 lg:hidden" aria-label={open ? "Close menu" : "Open menu"} aria-expanded={open} onClick={() => setOpen(!open)}>
              {open ? <X size={18} /> : <Menu size={18} />}
            </button>
          </div>
        </div>
        <nav aria-label="Sections" className={`${open ? "block" : "hidden"} space-y-0.5 p-2 lg:block`}>
          {SECTIONS.map(([href, label, Icon]) => {
            const active = href === "/" ? path === "/" : path.startsWith(href);
            return (
              <Link key={href} href={href} onClick={() => setOpen(false)} aria-current={active ? "page" : undefined}
                className={`flex items-center gap-2.5 rounded-md px-3 py-1.5 ${active ? "bg-accent/12 font-medium text-accent" : "text-soft hover:text-ink"}`}>
                <Icon size={16} aria-hidden />
                <span className="grow">{label}</span>
                {href === "/" && !!metrics?.pending_approvals && (
                  <span className="rounded-full bg-warn/15 px-1.5 text-xs text-warn" title="Decisions waiting for you">{metrics.pending_approvals}</span>
                )}
              </Link>
            );
          })}
        </nav>
        <p className={`${open ? "block" : "hidden"} px-5 py-3 text-xs text-soft lg:absolute lg:bottom-0 lg:block`} role="status">
          <span className={`mr-1.5 inline-block size-1.5 rounded-full ${live ? "bg-good" : "bg-warn"}`} aria-hidden />
          {live ? "Live updates on" : "Connecting to live updates"}
        </p>
      </aside>
      <main className="min-w-0">{children}</main>
    </div>
  );
}

function Notifications() {
  const [open, setOpen] = useState(false);
  const { data, mutate } = useApi<Notification[]>("/notifications");
  const unread = data?.filter((n) => !n.read_at).length ?? 0;
  const toggle = async () => {
    setOpen(!open);
    if (!open && unread) {
      await api("/notifications/read", { method: "POST" });
      await mutate();
    }
  };
  return (
    <div className="relative">
      <button type="button" className="relative p-1.5" aria-label={`Notifications, ${unread} unread`} aria-expanded={open} onClick={toggle}>
        <Bell size={17} />
        {unread > 0 && <span className="absolute top-0.5 right-0.5 size-2 rounded-full bg-bad" />}
      </button>
      {open && (
        <div className="absolute right-0 z-20 mt-1 max-h-96 w-80 overflow-auto rounded-lg border border-line bg-card p-2 shadow-lg lg:right-auto lg:left-0">
          {!data?.length && <p className="p-3 text-soft">Nothing yet.</p>}
          {data?.map((n) => (
            <Link key={n.id} href={n.project_id ? `/projects/${n.project_id}` : "/"} onClick={() => setOpen(false)} className="block rounded-md px-3 py-2 hover:bg-ink/5">
              <span className="line-clamp-2">{n.title}</span>
              <span className="text-xs text-soft">{when(n.created_at)}</span>
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}
