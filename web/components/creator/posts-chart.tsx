"use client";

import { useMemo, useRef, useState } from "react";
import { Picture } from "@/components/parts";
import type { Post } from "@/lib/api";
import { compact, day, times } from "@/lib/format";
import { useWidth } from "@/lib/use-width";
import { cn } from "@/lib/utils";

const H = 320;
const LEFT = 44;
const TOP = 74; // room for the covers above the highest post
const BOTTOM = 14;
const COVER = { w: 33, h: 44 };

/** A scale where each step multiplies, fitted to the data, with round numbers to read it by. */
export function logScale(values: number[]) {
  const seen = values.filter((v) => v > 0);
  const lo = Math.log10(Math.min(...seen, 1e12)) - 0.12;
  const hi = Math.max(Math.log10(Math.max(...seen, 1)) + 0.12, lo + 0.5);
  const ticks = [[1], [1, 3], [1, 2, 5], [1, 1.5, 2, 3, 4, 5, 6, 8]]
    .map((steps) => {
      const all: number[] = [];
      for (let p = Math.floor(lo); p <= hi; p++) for (const s of steps) all.push(s * 10 ** p);
      return all.filter((t) => t >= 1 && Math.log10(t) >= lo && Math.log10(t) <= hi);
    })
    .find((t, i, sets) => t.length >= 3 || i === sets.length - 1)!;
  return { ticks, at: (v: number) => Math.max(0, Math.log10(Math.max(v, 1)) - lo) / (hi - lo) };
}

/** Every post against the typical one, oldest to newest, with the covers of the biggest breakouts. */
export function PostsChart({ posts, typical }: { posts: Post[]; typical: number }) {
  const [box, width] = useWidth<HTMLDivElement>();
  const plot = useRef<HTMLDivElement>(null);
  const [on, setOn] = useState<number | null>(null);
  const items = useMemo(() => [...posts].reverse(), [posts]);
  const scale = logScale(items.map((p) => p.views));
  const slot = Math.max(0, width - LEFT) / items.length;
  const x = (i: number) => LEFT + slot * (i + 0.5);
  const y = (v: number) => TOP + (H - TOP - BOTTOM) * (1 - scale.at(v));
  const base = y(typical);
  const every = Math.max(1, Math.ceil(items.length / Math.max(2, Math.floor((width - LEFT) / 130))));
  const hover = on === null ? null : items[on];
  const small = slot < 9;

  // Covers go on the biggest breakouts first, and are left out where they would hide another post.
  const covers = useMemo(() => {
    if (!width) return [];
    const kept: { i: number; left: number; top: number }[] = [];
    const spot = (i: number) => ({ i, left: Math.min(x(i) - COVER.w / 2, width - COVER.w), top: y(items[i].views) - COVER.h - 9 });
    const biggest = items.map((_, i) => i).filter((i) => items[i].breakout && items[i].cover).sort((a, b) => items[b].views - items[a].views);
    for (const i of biggest) {
      const s = spot(i);
      const hitsCover = kept.some((k) => Math.abs(k.left - s.left) < COVER.w + 6 && Math.abs(k.top - s.top) < COVER.h + 24);
      const hitsPost = items.some((p, n) => n !== i && x(n) > s.left - 5 && x(n) < s.left + COVER.w + 5 && y(p.views) > s.top - 18 && y(p.views) < s.top + COVER.h + 5);
      if (!hitsCover && !hitsPost) kept.push(s);
    }
    return kept;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [items, width]);

  const step = (by: number) => setOn((i) => Math.max(0, Math.min(items.length - 1, (i ?? items.length) + by)));
  const nearest = (clientX: number) => {
    const left = plot.current!.getBoundingClientRect().left;
    return Math.max(0, Math.min(items.length - 1, Math.floor((clientX - left - LEFT) / slot)));
  };

  return (
    <figure className="mt-7">
      <figcaption className="mb-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
        <span className="font-medium text-foreground">Views of each post, oldest to newest</span>
        <span className="inline-flex items-center gap-1.5">
          <span className="size-2 rounded-full bg-(--plot-1)" /> Breakout
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="size-2 rounded-full bg-subtle" /> Other post
        </span>
        {items.some((p) => p.fresh) && (
          <span className="inline-flex items-center gap-1.5">
            <span className="size-2 rounded-full border-[1.5px] border-subtle" /> Still new
          </span>
        )}
        <span className="inline-flex items-center gap-1.5">
          <span className="w-4 border-t border-dashed border-muted-foreground" /> Typical, {compact(typical)}
        </span>
      </figcaption>
      <div ref={box}>
        <div
          ref={plot}
          tabIndex={0}
          role="group"
          aria-label="Views of each post. Use the arrow keys to go through them and Enter to open one. The same numbers are in the table called Every post."
          className="relative cursor-pointer rounded-[5px] outline-none focus-visible:ring-2 focus-visible:ring-ring"
          style={{ height: H + 18 }}
          onPointerMove={(e) => setOn(nearest(e.clientX))}
          onPointerLeave={() => setOn(null)}
          onBlur={() => setOn(null)}
          onClick={(e) => (e.nativeEvent as PointerEvent).pointerType !== "touch" && window.open(items[nearest(e.clientX)].url, "_blank", "noreferrer")}
          onKeyDown={(e) => {
            if (e.key === "ArrowLeft") step(-1);
            else if (e.key === "ArrowRight") step(1);
            else if (e.key === "Enter" && hover) window.open(hover.url, "_blank", "noreferrer");
            else return;
            e.preventDefault();
          }}
        >
          {width > 0 && (
            <svg width={width} height={H + 18} aria-hidden className="block">
              {scale.ticks.map((t) => (
                <g key={t}>
                  <line x1={LEFT} x2={width} y1={y(t)} y2={y(t)} className="stroke-grid-line" />
                  <text x={LEFT - 10} y={y(t) + 4} textAnchor="end" className="fill-subtle text-2xs tabular">
                    {compact(t)}
                  </text>
                </g>
              ))}
              {on !== null && <rect x={LEFT + slot * on} y={0} width={slot} height={H} className="fill-foreground/5" />}
              <line x1={LEFT} x2={width} y1={base} y2={base} strokeDasharray="4 4" className="stroke-muted-foreground" />
              {items.map((p, i) => (
                <g key={p.id}>
                  <line x1={x(i)} x2={x(i)} y1={base} y2={y(p.views)} strokeWidth={small ? 1 : 1.5} className={p.breakout ? "stroke-(--plot-1) opacity-60" : "stroke-faint"} />
                  <circle cx={x(i)} cy={y(p.views)} r={(p.breakout ? 4.5 : 3.5) - (small ? 1 : 0)} strokeWidth={p.fresh ? 1.5 : small ? 1 : 2} className={p.fresh ? `fill-background ${p.breakout ? "stroke-(--plot-1)" : "stroke-subtle"}` : `stroke-background ${p.breakout ? "fill-(--plot-1)" : "fill-subtle"}`} />
                </g>
              ))}
              {items.map((p, i) =>
                (items.length - 1 - i) % every === 0 && x(i) > LEFT + 20 ? (
                  <text key={p.id} x={Math.min(x(i), width - 18)} y={H + 14} textAnchor="middle" className="fill-subtle text-2xs">
                    {day(p.created)}
                  </text>
                ) : null,
              )}
            </svg>
          )}
          {covers.map(({ i, left, top }) => (
            <div key={items[i].id} aria-hidden className={cn("pointer-events-none absolute text-center transition-opacity", on !== null && on !== i && "opacity-40")} style={{ left, top, width: COVER.w }}>
              <span className="absolute bottom-full left-1/2 mb-0.5 -translate-x-1/2 text-2xs whitespace-nowrap text-gold-ink tabular">{times(items[i].ratio)}</span>
              <Picture src={items[i].cover} className="h-11 w-full rounded-[4px] ring-1 ring-(--plot-1)" />
            </div>
          ))}
          {hover && on !== null && (
            <div
              role="status"
              className="pointer-events-none absolute z-10 flex w-64 gap-2.5 rounded-md border border-control-border bg-popover p-2 text-xs shadow-overlay"
              style={{ left: Math.max(LEFT, Math.min(width - 256, x(on) - 128)), ...(y(hover.views) > H * 0.55 ? { bottom: H + 18 - y(hover.views) + 12 } : { top: y(hover.views) + 14 }) }}
            >
              <Picture src={hover.cover} className="h-20 w-15 rounded-[4px]" />
              <div className="min-w-0">
                <p>
                  <span className="font-medium">{compact(hover.views)}</span> <span className="text-muted-foreground">views, </span>
                  <span className={hover.breakout ? "text-gold-ink" : "text-muted-foreground"}>{times(hover.ratio)} typical</span>
                </p>
                <p className="line-clamp-2 text-muted-foreground">{hover.caption || "No caption"}</p>
                <p className="text-subtle">
                  {day(hover.created, true)}
                  {hover.fresh && ", still new"}
                </p>
              </div>
            </div>
          )}
        </div>
      </div>
    </figure>
  );
}
