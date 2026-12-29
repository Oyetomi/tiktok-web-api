"use client";

import { useMemo, useState } from "react";
import { Picture } from "@/components/parts";
import type { Post } from "@/lib/api";
import { plural } from "@/lib/format";
import { useWidth } from "@/lib/use-width";
import { cn } from "@/lib/utils";

const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const LEFT = 36;
const ROW = 34;
const PITCH = 8; // a dot and the space around it
const clock = (h: number) => `${String(h % 24).padStart(2, "0")}:00`;

/** The shortest stretch of the day that holds 8 in 10 posts, unless that's most of the day. */
function usualHours(posts: Post[]): { from: number; to: number } | null {
  const perHour = Array.from({ length: 24 }, (_, h) => posts.filter((p) => p.hour === h).length);
  for (let size = 1; size <= 14; size++) {
    const sums = perHour.map((_, from) => Array.from({ length: size }, (_, n) => perHour[(from + n) % 24]).reduce((a, b) => a + b, 0));
    const most = Math.max(...sums);
    if (most >= posts.length * 0.8) return { from: sums.indexOf(most), to: (sums.indexOf(most) + size) % 24 };
  }
  return null;
}

/** Their week, with one dot for every post. */
export function Week({ posts }: { posts: Post[] }) {
  const [box, width] = useWidth<HTMLDivElement>();
  const [on, setOn] = useState<string | null>(null);
  const hours = width && width < 620 ? 3 : 1; // hours per column
  const cells = useMemo(() => {
    const out = new Map<string, Post[]>();
    // Breakouts first, so they are always among the dots that fit.
    for (const p of posts.toSorted((a, b) => Number(b.breakout) - Number(a.breakout))) {
      const key = `${p.weekday}-${Math.floor(p.hour / hours)}`;
      out.set(key, [...(out.get(key) ?? []), p]);
    }
    return out;
  }, [posts, hours]);
  const columns = 24 / hours;
  const wide = Math.max(0, (width - LEFT) / columns);
  const across = Math.max(1, Math.min(4, Math.floor((wide - 4) / PITCH)));
  const room = across * 3;
  const name = (key: string) => {
    const [d, c] = key.split("-").map(Number);
    return `${DAYS[d]}, ${clock(c * hours)} to ${clock((c + 1) * hours)}`;
  };
  const habit = useMemo(() => usualHours(posts), [posts]);
  const open = on ? cells.get(on) : undefined;
  const [row, column] = (on ?? "0-0").split("-").map(Number);

  return (
    <section>
      <h2 className="text-md font-medium">When they post</h2>
      <div className="mb-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-muted-foreground">
        {habit ? (
          <p>
            8 in 10 posts go up between{" "}
            <span className="font-medium text-foreground">
              {clock(habit.from)} and {clock(habit.to)}
            </span>
            . Times are in your time zone.
          </p>
        ) : (
          <p>They post around the clock. Times are in your time zone.</p>
        )}
        <span className="flex gap-4 text-xs sm:ml-auto">
          <span className="inline-flex items-center gap-1.5">
            <span className="size-1.5 rounded-full bg-(--plot-1)" /> Breakout
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="size-1.5 rounded-full bg-subtle" /> Other post
          </span>
        </span>
      </div>
      <div ref={box} className="relative" onPointerLeave={() => setOn(null)}>
        {width > 0 && (
          <>
            <div className="overflow-hidden rounded-lg border bg-panel" style={{ marginLeft: LEFT }}>
              {DAYS.map((d, r) => (
                <div key={d} className="flex border-b border-grid-line last:border-b-0" style={{ height: ROW }}>
                  {Array.from({ length: columns }, (_, c) => {
                    const key = `${r}-${c}`;
                    const here = cells.get(key) ?? [];
                    const breakouts = here.filter((p) => p.breakout).length;
                    return (
                      <div
                        key={c}
                        {...(here.length && { tabIndex: 0, role: "img", "aria-label": `${name(key)}: ${plural(here.length, "post")}, ${plural(breakouts, "breakout")}`, onFocus: () => setOn(key), onBlur: () => setOn(null) })}
                        onPointerEnter={() => setOn(here.length ? key : null)}
                        className={cn("grid flex-1 place-items-center outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset", c > 0 && (c * hours) % 6 === 0 && "border-l border-grid-line", on === key && "bg-accent")}
                      >
                        {here.length > 0 && (
                          <span className="flex flex-wrap content-center justify-center gap-0.5" style={{ maxWidth: across * PITCH }}>
                            {here.slice(0, here.length > room ? room - 1 : room).map((p) => (
                              <span key={p.id} className={cn("size-1.5 rounded-full", p.breakout ? "bg-(--plot-1)" : "bg-subtle")} />
                            ))}
                            {here.length > room && <span className="text-[8px] leading-1.5 text-muted-foreground">+</span>}
                          </span>
                        )}
                      </div>
                    );
                  })}
                </div>
              ))}
            </div>
            {DAYS.map((d, r) => (
              <span key={d} aria-hidden className="absolute left-0 text-2xs text-subtle" style={{ top: ROW * r + ROW / 2 - 7 }}>
                {d.slice(0, 3)}
              </span>
            ))}
            <div aria-hidden className="relative mt-1 h-4 text-2xs text-subtle" style={{ marginLeft: LEFT }}>
              {[0, 6, 12, 18].map((h) => (
                <span key={h} className="absolute" style={{ left: (wide * h) / hours }}>
                  {clock(h)}
                </span>
              ))}
              <span className="absolute right-0">24:00</span>
            </div>
          </>
        )}
        {on && open && (
          <div className="pointer-events-none absolute z-10 rounded-md border border-control-border bg-popover p-2 text-xs whitespace-nowrap shadow-overlay" style={{ left: Math.max(0, Math.min(width - 190, LEFT + wide * (column + 0.5) - 95)), ...(row < 4 ? { top: ROW * (row + 1) + 6 } : { bottom: 20 + ROW * (7 - row) + 6 }) }}>
            <p className="text-muted-foreground">{name(on)}</p>
            <p className="mb-1.5">
              <span className="font-medium">{plural(open.length, "post")}</span>
              {open.some((p) => p.breakout) && <span className="text-gold-ink">, {plural(open.filter((p) => p.breakout).length, "breakout")}</span>}
            </p>
            <span className="flex gap-1">
              {open.slice(0, 5).map((p) => (
                <Picture key={p.id} src={p.cover} className={cn("h-11 w-[33px] rounded-[3px]", p.breakout && "ring-1 ring-(--plot-1)")} />
              ))}
            </span>
          </div>
        )}
      </div>
    </section>
  );
}
