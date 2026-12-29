"use client";

import { useState } from "react";
import { Info, Picture } from "@/components/parts";
import type { Post, Report } from "@/lib/api";
import { compact, day, percent, times } from "@/lib/format";
import { useWidth } from "@/lib/use-width";
import { cn } from "@/lib/utils";
import { logScale } from "./posts-chart";
import { swarm } from "@/lib/swarm";
import { Reactions } from "./reactions";
import { ABOUT, Profile } from "./report-view";

const FILL = ["bg-(--plot-1)", "bg-(--plot-2)"];

export function Compare({ a, b }: { a: Report; b: Report }) {
  const both = [a, b];
  const rows: { label: string; info?: string; of: (r: Report) => number | null; show: (n: number) => string }[] = [
    { label: "Followers", of: (r) => r.creator.followers, show: compact },
    { label: "Typical views", info: ABOUT.typical, of: (r) => r.summary.typical_views, show: compact },
    { label: "Typical views per follower", info: "Shows who reaches further than their own followers, whatever their size.", of: (r) => (r.creator.followers ? r.summary.typical_views / r.creator.followers : null), show: percent },
    { label: "Engagement", info: ABOUT.engagement, of: (r) => r.summary.engagement, show: percent },
    { label: "Breakouts", info: ABOUT.breakouts, of: (r) => (r.summary.posts ? r.summary.breakouts / r.summary.posts : null), show: (n) => `${Math.round(n * 100)}% of posts` },
    { label: "Posts a week", of: (r) => r.summary.per_week, show: String },
  ];
  return (
    <>
      <div className="grid gap-6 sm:grid-cols-2">
        {both.map((r, i) => (
          <Profile key={r.creator.username} creator={r.creator} dot={FILL[i]} />
        ))}
      </div>
      <section>
        <h2 className="mb-2.5 text-md font-medium">Side by side</h2>
        <div className="scrollbar-thin overflow-x-auto rounded-lg border">
          <table className="w-full min-w-[520px] table-fixed text-sm">
            <thead>
              <tr className="text-xs text-muted-foreground *:border-b *:px-3.5 *:py-2 *:font-medium">
                <th className="w-[36%] text-left">From their latest posts</th>
                {both.map((r, i) => (
                  <th key={i} className="truncate text-right">
                    <span className={cn("mr-1.5 inline-block size-2 rounded-[2px]", FILL[i])} />@{r.creator.username}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => {
                const [x, y] = both.map(row.of);
                return (
                  <tr key={row.label} className="border-b border-grid-line *:px-3.5 *:py-2 last:border-b-0 hover:bg-row-hover">
                    <th scope="row" className="text-left font-normal text-muted-foreground">
                      <span className="flex items-center gap-1">
                        {row.label} {row.info && <Info>{row.info}</Info>}
                      </span>
                    </th>
                    {[x, y].map((v, i) => {
                      const other = i ? x : y;
                      const ahead = v !== null && other !== null && v > other;
                      return (
                        <td key={i} className={cn("text-right font-mono text-xs", ahead ? "font-medium" : "text-muted-foreground")}>
                          {ahead && <span className="sr-only">Ahead: </span>}
                          {v === null ? "Unknown" : row.show(v)}
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>
      <Spread both={both} />
      <Reactions title="What people do after watching" sides={both.map((r, i) => ({ name: `@${r.creator.username}`, fill: FILL[i], of: (k) => r.reactions.find((x) => x.kind === k)!.all }))} />
      <section className="grid gap-8 pb-6 lg:grid-cols-2">
        {both.map((r, i) => (
          <div key={i} className="min-w-0">
            <h2 className="mb-2.5 flex items-center gap-1.5 text-md font-medium">
              <span className={cn("size-2 rounded-[2px]", FILL[i])} /> Biggest posts from @{r.creator.username}
            </h2>
            <ul className="divide-y divide-grid-line overflow-hidden rounded-lg border bg-panel">
              {r.posts
                .toSorted((p, q) => q.views - p.views)
                .slice(0, 5)
                .map((p) => (
                  <li key={p.id}>
                    <a href={p.url} target="_blank" rel="noreferrer" className="flex items-center gap-3 px-3 py-1.5 text-sm outline-none hover:bg-row-hover focus-visible:bg-row-hover">
                      <Picture src={p.cover} className="h-10 w-7.5 rounded-[3px]" />
                      <span className="min-w-0 flex-1 truncate">{p.caption || <span className="text-subtle">No caption</span>}</span>
                      <span className="font-mono text-xs">{compact(p.views)}</span>
                      <span className={cn("w-12 text-right font-mono text-xs", p.breakout ? "text-gold-ink" : "text-muted-foreground")}>{times(p.ratio)}</span>
                    </a>
                  </li>
                ))}
              {!r.posts.length && <li className="px-3.5 py-5 text-center text-sm text-muted-foreground">No public posts.</li>}
            </ul>
          </div>
        ))}
      </section>
    </>
  );
}

const ROW = 64;
const LEFT = 120;

/** Every post of both creators on one scale. */
function Spread({ both }: { both: Report[] }) {
  const [box, width] = useWidth<HTMLDivElement>();
  const [on, setOn] = useState<{ row: number; post: Post } | null>(null);
  const all = both.flatMap((r) => r.posts.map((p) => p.views));
  if (!all.length) return null;
  const scale = logScale(all);
  const x = (v: number) => LEFT + 8 + scale.at(v) * (width - LEFT - 32);
  const height = ROW * both.length;
  const lifts = both.map((r) => swarm(r.posts.map((p) => x(p.views)), 9, ROW / 2 - 8));
  return (
    <figure>
      <figcaption className="mb-2 text-xs text-muted-foreground">
        <span className="font-medium text-foreground">Views of each post</span>
        <span className="ml-4">The line marks each creator&apos;s typical post.</span>
      </figcaption>
      <div ref={box} className="relative" onPointerLeave={() => setOn(null)}>
        {width > 0 && (
          <svg width={width} height={height + 20} className="block" role="img" aria-label={both.map((r) => `@${r.creator.username}: typical post ${compact(r.summary.typical_views)} views`).join(". ")}>
            {scale.ticks.map((t) => (
              <g key={t}>
                <line x1={x(t)} x2={x(t)} y1={0} y2={height} className="stroke-grid-line" />
                <text x={x(t)} y={height + 15} textAnchor="middle" className="fill-subtle text-2xs">
                  {compact(t)}
                </text>
              </g>
            ))}
            {both.map((r, row) => {
              const mid = ROW * (row + 0.5);
              const typical = x(r.summary.typical_views);
              const color = row ? "fill-(--plot-2)" : "fill-(--plot-1)";
              return (
                <g key={row}>
                  <text x={0} y={mid + 4} className="fill-muted-foreground text-xs">
                    @{r.creator.username.length > 15 ? `${r.creator.username.slice(0, 14)}…` : r.creator.username}
                  </text>
                  {r.posts.map((p, i) => (
                    <circle key={p.id} cx={x(p.views)} cy={mid + lifts[row][i]} r={on?.post.id === p.id ? 6 : 4.5} className={cn(color, "stroke-background")} fillOpacity={0.85} strokeWidth={1} />
                  ))}
                  {r.posts.length > 0 && <line x1={typical} x2={typical} y1={mid - 24} y2={mid + 24} strokeWidth={2} className="stroke-foreground" />}
                  {/* A band under the pointer finds the nearest post, so small dots are easy to hit. */}
                  <rect
                    x={LEFT}
                    y={ROW * row}
                    width={Math.max(0, width - LEFT)}
                    height={ROW}
                    fill="transparent"
                    onPointerMove={(e) => {
                      const at = e.clientX - e.currentTarget.ownerSVGElement!.getBoundingClientRect().left;
                      const near = r.posts.reduce<Post | null>((m, p) => (!m || Math.abs(x(p.views) - at) < Math.abs(x(m.views) - at) ? p : m), null);
                      if (near) setOn({ row, post: near });
                    }}
                  />
                </g>
              );
            })}
          </svg>
        )}
        {on && (
          <div className="pointer-events-none absolute z-10 w-56 rounded-md border border-control-border bg-popover px-3 py-2 text-xs shadow-overlay" style={{ left: Math.max(0, Math.min(width - 224, x(on.post.views) - 112)), top: ROW * (on.row + 0.5) + 18 }}>
            <p>
              <span className="font-medium">{compact(on.post.views)}</span> <span className="text-muted-foreground">views, {day(on.post.created)}</span>
            </p>
            <p className="line-clamp-2 text-muted-foreground">{on.post.caption || "No caption"}</p>
          </div>
        )}
      </div>
    </figure>
  );
}
