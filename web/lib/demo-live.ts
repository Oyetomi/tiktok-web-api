import type { LiveItem } from "@/lib/api";

// Everything here is invented: no real people, and no real LIVE.
const PEOPLE = ["Amara", "Teo", "Lina 🌻", "Kofi", "Maya", "Jonas", "Sade", "Noor", "Ravi", "Elif", "Bea", "Tunde"];
const LINES = [
  "it smells good from here 😂", "how long do the tomatoes roast?", "hello from Lisbon 👋", "that pot is HUGE", "first time here, following!",
  "do you sell the spice mix?", "my grandma does it the same way", "turn the heat down a bit 🙏", "what rice is that?", "I'm so hungry now",
  "can you show the sauce again?", "🔥🔥🔥", "saving this for the weekend", "how many people is this for?", "the onions look perfect",
  "is that bay leaf?", "hi from Accra", "please post the recipe", "the colour is perfect now", "who gets the first plate?",
];
const SMALL: [string, number][] = [["Rose", 1], ["Rose", 1], ["Rose", 1], ["Heart Me", 1], ["Doughnut", 30], ["Paper Crane", 99]];
const TICK = 500;
const HISTORY = 240_000;

/** Numbers that look random but are the same on every visit (mulberry32). */
function dice(seed: number) {
  return () => {
    seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Play an invented LIVE, starting with its last four minutes. Returns a function that stops it. */
export function playLive(onItems: (items: LiveItem[], at: number) => void): () => void {
  const roll = dice(7);
  const pick = <T,>(from: T[]) => from[Math.floor(roll() * from.length)];
  let [n, likes, crowd, excited] = [0, 48_200, 1840, 0];
  let lines: string[] = [];
  const someone = () => {
    const name = pick(PEOPLE);
    return { name, username: name.split(" ")[0].toLowerCase() };
  };
  const tick = (): LiveItem[] => {
    n += 1;
    const items: LiveItem[] = [];
    const gift = (name: string, each: number, count: number) => items.push({ kind: "gift", ...someone(), gift: name, count, diamonds: each * count });
    if (n % 400 === 330) {
      gift("Galaxy", 1000, 1);
      excited = 1;
    } else if (roll() < 0.022) {
      gift(...pick(SMALL), pick([1, 1, 1, 2, 5]));
    }
    excited *= 0.985;
    crowd += (1900 + 160 * Math.sin(n / 90) + 620 * excited - crowd) * 0.05 + (roll() - 0.5) * 14;
    if (n % 4 === 0) items.push({ kind: "viewers", count: Math.round(crowd) });
    if (roll() < 0.24 + 0.4 * excited) {
      if (!lines.length) lines = LINES.map((l) => [roll(), l] as const).sort((a, b) => a[0] - b[0]).map(([, l]) => l);
      items.push({ kind: "chat", ...someone(), text: lines.pop()! });
    }
    if (roll() < 0.03 + 0.05 * excited) items.push({ kind: "follow", ...someone() });
    if (roll() < 0.5) {
      const count = 1 + Math.floor(roll() * 9);
      likes += count;
      items.push({ kind: "like", ...someone(), count, total: likes });
    }
    return items;
  };

  const now = Date.now();
  onItems([{ kind: "room", title: "Example LIVE: cooking jollof rice for 50 people 🍛", viewers: crowd, started: Math.round(now / 1000) - 2900 }], now - HISTORY);
  for (let at = now - HISTORY + TICK; at < now; at += TICK) onItems(tick(), at);
  const timer = setInterval(() => onItems(tick(), Date.now()), TICK);
  return () => clearInterval(timer);
}
