export const words = (text: string) => text.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());

export function when(time: string | null): string {
  if (!time) return "";
  const date = new Date(time);
  const sameDay = date.toDateString() === new Date().toDateString();
  return date.toLocaleString(undefined, sameDay ? { hour: "2-digit", minute: "2-digit" } : { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

export function duration(seconds: number | null): string {
  if (seconds === null) return "No data yet";
  if (seconds < 90) return `${Math.round(seconds)} s`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} min`;
  return `${(seconds / 3600).toFixed(1)} h`;
}

export const money = (value: number) => (value > 0 && value < 0.01 ? "< $0.01" : `$${value.toFixed(2)}`);
export const count = (value: number) => new Intl.NumberFormat(undefined, { notation: value >= 10000 ? "compact" : "standard" }).format(value);

export const WORKFLOWS: Record<string, string> = { new_app: "New application", modify_repo: "Change to existing code", debug: "Bug fix" };
