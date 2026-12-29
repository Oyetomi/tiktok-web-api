import type { LiveItem } from "@/lib/api";

export interface ChatLine {
  id: number;
  kind: "chat" | "follow" | "share";
  name: string;
  text: string;
  earlier?: boolean;
}
export interface Gift {
  id: number;
  name: string;
  gift: string;
  count: number;
  diamonds: number;
}
export interface Giver {
  name: string;
  gifts: number;
  diamonds: number;
}
/** What happened in one slice of time. */
export interface Slice {
  watching: number;
  messages: number;
  diamonds: number;
  follows: number;
}

export interface State {
  phase: "joining" | "live" | "paused" | "reconnecting" | "ended" | "problem";
  problem: { title: string; hint: string };
  title: string;
  started: number;
  /** When you joined, in milliseconds. 0 until then. */
  since: number;
  events: number;
  watching: number;
  peak: number;
  /** Equal slices since you joined, each `step` milliseconds long. */
  slices: Slice[];
  step: number;
  chat: ChatLine[];
  chatTimes: number[];
  messages: number;
  gifts: Gift[];
  giftCount: number;
  givers: Record<string, Giver>;
  diamonds: number;
  follows: number;
  likes: number;
  totalLikes: number;
}

export const EMPTY: State = {
  phase: "joining", problem: { title: "", hint: "" }, title: "", started: 0, since: 0, events: 0, watching: 0, peak: 0, slices: [], step: 2000, chat: [], chatTimes: [],
  messages: 0, gifts: [], giftCount: 0, givers: {}, diamonds: 0, follows: 0, likes: 0, totalLikes: 0,
};

const KEEP_CHAT = 300;
const KEEP_GIFTS = 100;
const KEEP_SLICES = 240;

export type Action = { type: "reset" } | { type: "items"; items: LiveItem[]; at: number };

export function reduce(old: State, action: Action): State {
  if (action.type === "reset") return EMPTY;
  const { items, at } = action;
  const s: State = { ...old, chat: [...old.chat], gifts: [...old.gifts], slices: [...old.slices], givers: { ...old.givers }, chatTimes: old.chatTimes.filter((t) => at - t < 60_000) };
  const seen = (count: number) => {
    s.watching = count;
    s.peak = Math.max(s.peak, count);
  };
  let [messages, diamonds, follows] = [0, 0, 0];
  for (const i of items) {
    if (i.kind === "problem") {
      s.phase = "problem";
      s.problem = i;
      continue;
    }
    if (i.kind === "reconnecting") {
      s.phase = "reconnecting";
      continue;
    }
    if (i.kind === "end") {
      s.phase = "ended";
      continue;
    }
    if (s.phase !== "paused" || i.kind === "resume") s.phase = "live";
    if (i.kind === "room") {
      s.title = i.title;
      s.started = i.started;
      s.since ||= at;
      seen(i.viewers);
      continue;
    }
    s.events += 1;
    const id = s.events;
    if (i.kind === "pause") s.phase = "paused";
    else if (i.kind === "viewers") seen(i.count);
    else if (i.kind === "chat") {
      if (!i.earlier) {
        s.messages += 1;
        messages += 1;
        s.chatTimes.push(at);
      }
      s.chat.push({ id, kind: "chat", name: i.name, text: i.text, earlier: i.earlier });
    } else if (i.kind === "follow" || i.kind === "share") {
      if (i.kind === "follow") {
        s.follows += 1;
        follows += 1;
      }
      s.chat.push({ id, kind: i.kind, name: i.name || "Someone", text: i.kind === "follow" ? "followed" : "shared this LIVE" });
    } else if (i.kind === "like") {
      s.likes += i.count;
      s.totalLikes = Math.max(s.totalLikes, i.total);
    } else if (i.kind === "gift") {
      const who = i.username || i.name || "Someone";
      const before = s.givers[who];
      s.givers[who] = { name: i.name || who, gifts: (before?.gifts ?? 0) + i.count, diamonds: (before?.diamonds ?? 0) + i.diamonds };
      s.gifts.push({ id, name: i.name || "Someone", gift: i.gift, count: i.count, diamonds: i.diamonds });
      s.giftCount += i.count;
      s.diamonds += i.diamonds;
      diamonds += i.diamonds;
    }
  }
  s.chat = s.chat.slice(-KEEP_CHAT);
  s.gifts = s.gifts.slice(-KEEP_GIFTS);
  if (s.since) {
    const now = Math.floor((at - s.since) / s.step);
    // Quiet slices repeat the last viewer count, so the line carries on.
    while (s.slices.length <= now) s.slices.push({ watching: s.slices.at(-1)?.watching ?? s.watching, messages: 0, diamonds: 0, follows: 0 });
    const last = s.slices[now];
    s.slices[now] = { watching: s.watching, messages: last.messages + messages, diamonds: last.diamonds + diamonds, follows: last.follows + follows };
    // A long LIVE keeps its whole shape: once full, every two slices become one.
    while (s.slices.length > KEEP_SLICES) {
      const pairs: Slice[] = [];
      for (let n = 0; n < s.slices.length; n += 2) {
        const [a, b] = [s.slices[n], s.slices[n + 1]];
        pairs.push(b ? { watching: b.watching, messages: a.messages + b.messages, diamonds: a.diamonds + b.diamonds, follows: a.follows + b.follows } : a);
      }
      s.slices = pairs;
      s.step *= 2;
    }
  }
  return s;
}
