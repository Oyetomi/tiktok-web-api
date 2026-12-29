import type { Post } from "@/lib/api";

export const clock = (h: number) => `${String(h % 24).padStart(2, "0")}:00`;

/** The shortest stretch of the day that holds 8 in 10 posts, unless that's most of the day. */
export function usualHours(posts: Post[]): { from: number; to: number } | null {
  const perHour = Array.from({ length: 24 }, (_, h) => posts.filter((p) => p.hour === h).length);
  for (let size = 1; size <= 14; size++) {
    const sums = perHour.map((_, from) => Array.from({ length: size }, (_, n) => perHour[(from + n) % 24]).reduce((a, b) => a + b, 0));
    const most = Math.max(...sums);
    if (most >= posts.length * 0.8) return { from: sums.indexOf(most), to: (sums.indexOf(most) + size) % 24 };
  }
  return null;
}
