const whole = new Intl.NumberFormat("en-US");
const short = new Intl.NumberFormat("en-US", { notation: "compact", maximumSignificantDigits: 3 });

export const fmtInt = (n: number) => whole.format(n);

/** 738214 -> "738K" */
export const compact = (n: number) => short.format(n);

export const percent = (share: number | null | undefined) => (share == null ? "" : `${(share * 100).toFixed(1)}%`);

/** 128.4 -> "128", 3.27 -> "3.3" */
export const rate = (n: number) => (n >= 100 ? fmtInt(Math.round(n)) : n.toFixed(1));

/** 14.23 -> "14.2×", 0.08 -> "0.08×" */
export const times = (r: number) => `${r >= 100 ? Math.round(r) : r >= 0.1 || r === 0 ? r.toFixed(1) : r.toFixed(2)}×`;

export const plural = (n: number, one: string, many = `${one}s`) => `${fmtInt(n)} ${n === 1 ? one : many}`;

export function length(seconds: number): string {
  const s = Math.round(seconds);
  const h = Math.floor(s / 3600);
  const pad = (n: number) => String(n).padStart(2, "0");
  return h ? `${h}:${pad(Math.floor((s % 3600) / 60))}:${pad(s % 60)}` : `${Math.floor(s / 60)}:${pad(s % 60)}`;
}

/** A length of time in words that stay short: "42 s", "12 min", "3 h 20 min", "4 days". */
export function span(seconds: number): string {
  const m = Math.floor(seconds / 60);
  if (m < 1) return `${Math.max(0, Math.floor(seconds))} s`;
  if (m < 60) return `${m} min`;
  const h = Math.floor(m / 60);
  return h < 48 ? `${h} h${m % 60 ? ` ${m % 60} min` : ""}` : `${Math.floor(h / 24)} days`;
}

export function timeAgo(unix: number): string {
  const s = Math.round(Date.now() / 1000 - unix);
  if (s < 45) return "just now";
  const m = Math.round(s / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.round(m / 60);
  if (h < 24) return `${h}h ago`;
  const d = Math.round(h / 24);
  return d < 30 ? `${d}d ago` : day(unix);
}

export function day(unix: number, full = false): string {
  const at = new Date(unix * 1000);
  const thisYear = at.getFullYear() === new Date().getFullYear();
  return at.toLocaleDateString("en-US", { ...(full && { weekday: "short" }), month: "short", day: "numeric", ...(!thisYear && { year: "numeric" }) });
}

/** The parts of a TikTok username that `name`, `@name` and a profile link share. */
export function toUsername(text: string): string {
  const link = text.match(/tiktok\.com\/@([\w.]+)/);
  return (link ? link[1] : text.trim().replace(/^@+/, "")).toLowerCase();
}
