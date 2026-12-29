import { BASE, EXAMPLES, EXAMPLE_LIVE } from "@/lib/demo";

export interface Creator {
  username: string;
  name: string;
  bio: string;
  verified: boolean;
  avatar: string;
  url: string;
  followers: number;
  likes: number;
  videos: number;
}

export interface Post {
  id: string;
  url: string;
  caption: string;
  cover: string;
  created: number;
  seconds: number;
  photos: number;
  sound: string;
  views: number;
  likes: number;
  comments: number;
  shares: number;
  saves: number;
  engagement: number | null;
  ratio: number;
  breakout: boolean;
  fresh: boolean;
  pinned: boolean;
  /** 0 is Monday. Both are in your time zone. */
  weekday: number;
  hour: number;
}

export type Verdict = "better" | "worse" | "same" | "early" | "most";
export interface Group {
  name: string;
  /** Post IDs. */
  posts: string[];
  typical_views: number;
  ratio: number | null;
  verdict: Verdict;
}
/** Median reactions for every 1,000 views. */
export interface Reaction {
  kind: "likes" | "comments" | "shares" | "saves";
  all: number | null;
  breakouts: number | null;
  others: number | null;
  /** How breakouts compare with the other posts. */
  verdict: Verdict;
}
export type PatternKey = "time" | "weekday" | "length" | "sound" | "hashtag";

export interface Report {
  creator: Creator;
  summary: { posts: number; typical_views: number; breakouts: number; engagement: number | null; per_week: number | null; since: number };
  posts: Post[];
  reactions: Reaction[];
  patterns: Record<PatternKey, Group[]>;
  read_at: number;
}

/** Something to tell the person: what happened and what to do next. */
export class Problem extends Error {
  constructor(
    title: string,
    public hint = "",
  ) {
    super(title);
  }
}

export const STOPPED = new Problem("The app has stopped.", "Run tiktokrapi app in your terminal again, then reload this page.");

async function getExample(name: string): Promise<Report> {
  if (!EXAMPLES.some((e) => e.username === name)) {
    throw new Problem(`@${name} isn't one of the saved examples.`, `The demo has ${EXAMPLES.map((e) => `@${e.username}`).join(", ")}. Install the app to look up any public creator.`);
  }
  const res = await fetch(`${BASE}/examples/${name}.json`).catch(() => null);
  if (!res?.ok) throw new Problem("This example didn't load.", "Check your internet connection, then reload the page.");
  const report: Report = await res.json();
  const here = (picture: string) => picture && `${BASE}/examples/${picture}`;
  return { ...report, creator: { ...report.creator, avatar: here(report.creator.avatar) }, posts: report.posts.map((p) => ({ ...p, cover: here(p.cover) })) };
}

export async function getReport(name: string, fresh = false, signal?: AbortSignal): Promise<Report> {
  if (process.env.NEXT_PUBLIC_DEMO) return getExample(name);
  const q = new URLSearchParams({
    name,
    tz: Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC",
    offset: String(-new Date().getTimezoneOffset()),
    ...(fresh && { fresh: "1" }),
  });
  let res: Response;
  try {
    res = await fetch(`/api/creator?${q}`, { signal });
  } catch (e) {
    if (signal?.aborted) throw e;
    throw STOPPED;
  }
  const body = await res.json().catch(() => null);
  if (!res.ok || !body) throw new Problem(body?.error?.title ?? "Something went wrong in the app.", body?.error?.hint ?? "Look in the terminal for details.");
  return body;
}

interface Person {
  name: string;
  username: string;
}
export type LiveItem =
  | { kind: "room"; title: string; viewers: number; started: number }
  | ({ kind: "chat"; text: string; /** Sent before you joined. */ earlier?: boolean } & Person)
  | ({ kind: "gift"; gift: string; count: number; diamonds: number } & Person)
  | ({ kind: "like"; count: number; total: number } & Person)
  | ({ kind: "join" | "follow" | "share" } & Person)
  | { kind: "viewers"; count: number }
  | { kind: "reconnecting"; attempt: number }
  | { kind: "pause" | "resume" | "end" }
  | { kind: "problem"; title: string; hint: string };

/** Follow a LIVE. Returns a function that leaves it. */
export function followLive(name: string, onItems: (items: LiveItem[], at?: number) => void): () => void {
  if (process.env.NEXT_PUBLIC_DEMO) {
    if (name !== EXAMPLE_LIVE) {
      onItems([{ kind: "problem", title: "The demo has one invented LIVE.", hint: "Install the app to follow any LIVE as it happens." }]);
      return () => {};
    }
    let stop: (() => void) | null = null;
    let left = false;
    import("@/lib/demo-live").then(({ playLive }) => {
      if (!left) stop = playLive(onItems);
    });
    return () => {
      left = true;
      stop?.();
    };
  }
  const source = new EventSource(`/api/live?${new URLSearchParams({ name })}`);
  source.onmessage = (e) => {
    const items: LiveItem[] = JSON.parse(e.data);
    if (items.some((i) => i.kind === "end" || i.kind === "problem")) source.close();
    onItems(items);
  };
  source.onerror = () => {
    source.close(); // the app itself reconnects to TikTok, so this means the app is gone
    onItems([{ kind: "problem", title: STOPPED.message, hint: STOPPED.hint }]);
  };
  return () => source.close();
}
