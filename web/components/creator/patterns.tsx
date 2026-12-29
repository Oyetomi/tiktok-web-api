"use client";

import { useMemo, useState } from "react";
import { Info } from "@/components/parts";
import { Button } from "@/components/ui/button";
import { Segmented } from "@/components/ui/segmented";
import type { Group, PatternKey, Post, Report, Verdict } from "@/lib/api";
import { compact, plural, times } from "@/lib/format";
import { useWidth } from "@/lib/use-width";
import { cn } from "@/lib/utils";
import { swarm } from "@/lib/swarm";
import { logScale } from "./posts-chart";

const CUTS: { value: PatternKey; label: string; none: string }[] = [
  { value: "time", label: "Time of day", none: "No time of day stands out." },
  { value: "weekday", label: "Weekday", none: "No weekday stands out." },
  { value: "length", label: "Length", none: "No length stands out." },
  { value: "sound", label: "Sound", none: "No sound stands out." },
  { value: "hashtag", label: "Hashtag", none: "No hashtag stands out." },
];
const SAYS: Record<Verdict, [string, string]> = {
  better: ["Better", "text-ok"],
  worse: ["Worse", "text-warn"],
  same: ["About the same", "text-muted-foreground"],
  early: ["Too few posts to say", "text-subtle"],
  most: ["Nearly every post", "text-subtle"],
};
const FEW = 8;

/** What their better posts have in common, with every post drawn, so small samples look small. */
export function Patterns({ report: { patterns, posts } }: { report: Report }) {
  const [by, setBy] = useState<PatternKey>("time");
  const [more, setMore] = useState(false);
  const [axis, width] = useWidth<HTMLDivElement>();
  const byId = useMemo(() => new Map(posts.map((p) => [p.id, p])), [posts]);
  const scale = logScale(posts.map((p) => p.views));
  const x = (v: number) => 6 + scale.at(v) * Math.max(0, width - 12);
  const cut = CUTS.find((c) => c.value === by)!;
  const groups = patterns[by];
  const best = groups.filter((g) => g.verdict === "better").sort((a, b) => (b.ratio ?? 0) - (a.ratio ?? 0))[0];
  const long = by === "sound" || by === "hashtag";
  const shown = long && !more ? groups.slice(0, FEW) : groups;

  return (
    <section>
      <div className="mb-1 flex flex-wrap items-center gap-x-4 gap-y-2">
        <h2 className="flex items-center gap-1 text-md font-medium">
          What gets them views
          <Info>Better or worse means the difference from their other posts is unlikely to be luck. It shows what happened together, not what caused it.</Info>
        </h2>
        <div className="scrollbar-thin max-w-full overflow-x-auto">
          <Segmented label="Compare posts by" value={by} options={CUTS} onChange={(v) => (setBy(v), setMore(false))} />
        </div>
      </div>
      <p className="mb-3 text-sm text-muted-foreground">
        {best ? (
          <>
            <span className="font-medium text-foreground">{best.name}</span> gets {times(best.ratio ?? 0)} the views of their other posts.
          </>
        ) : (
          cut.none
        )}{" "}
        Each dot is a post, and the line marks the typical one.
      </p>
      {groups.length === 0 ? (
        <p className="rounded-lg border bg-panel px-3.5 py-5 text-center text-sm text-muted-foreground">These posts don&apos;t use any {by === "hashtag" ? "hashtags" : "sounds"}.</p>
      ) : (
        <div className="scrollbar-thin overflow-x-auto rounded-lg border">
          <table className="w-full min-w-[640px] table-fixed text-sm">
            <thead>
              <tr className="text-left text-xs text-muted-foreground *:border-b *:px-3.5 *:py-2 *:font-medium">
                <th className="w-[24%]">{cut.label}</th>
                <th className="w-16 text-right">Posts</th>
                <th>
                  <div ref={axis} className="relative h-4 font-normal text-subtle">
                    <span className="sr-only">Views of each post</span>
                    {width > 0 &&
                      scale.ticks.map((t) => (
                        <span key={t} aria-hidden className="absolute -translate-x-1/2 text-2xs leading-4" style={{ left: x(t) }}>
                          {compact(t)}
                        </span>
                      ))}
                  </div>
                </th>
                <th className="w-44">Compared to the rest</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((g) => (
                <Row key={g.name} g={g} posts={g.posts.map((id) => byId.get(id)).filter((p) => p !== undefined)} width={width} x={x} ticks={scale.ticks} />
              ))}
            </tbody>
          </table>
        </div>
      )}
      {long && groups.length > FEW && (
        <Button variant="ghost" size="sm" className="mt-2" onClick={() => setMore(!more)}>
          {more ? "Show fewer" : `Show all ${groups.length}`}
        </Button>
      )}
    </section>
  );
}

function Row({ g, posts, width, x, ticks }: { g: Group; posts: Post[]; width: number; x: (v: number) => number; ticks: number[] }) {
  const [says, tone] = SAYS[g.verdict];
  const lifts = swarm(posts.map((p) => x(p.views)), 7.5, 14);
  const certain = g.verdict === "better" || g.verdict === "worse";
  return (
    <tr className="border-b border-grid-line *:px-3.5 last:border-b-0 hover:bg-row-hover">
      <td className="truncate" title={g.name}>
        {g.name}
      </td>
      <td className="text-right font-mono text-xs">{posts.length}</td>
      <td>
        {width > 0 && (
          <svg width={width} height={40} role="img" aria-label={`Typical post ${compact(g.typical_views)} views, from ${plural(posts.length, "post")}`} className="block">
            {ticks.map((t) => (
              <line key={t} x1={x(t)} x2={x(t)} y1={0} y2={40} className="stroke-grid-line" />
            ))}
            {posts.map((p, i) => (
              <circle key={p.id} cx={x(p.views)} cy={20 + lifts[i]} r={3.75} strokeWidth={1} className={cn("stroke-background", p.breakout ? "fill-(--plot-1)" : "fill-subtle")} fillOpacity={0.9}>
                <title>{`${compact(p.views)} views: ${p.caption || "No caption"}`}</title>
              </circle>
            ))}
            {posts.length > 1 && <line x1={x(g.typical_views)} x2={x(g.typical_views)} y1={6} y2={34} strokeWidth={2} className="stroke-foreground" />}
          </svg>
        )}
      </td>
      <td className={cn("text-xs", tone)}>
        {says}
        {certain && g.ratio !== null && <span className="ml-1.5 font-mono text-muted-foreground">{times(g.ratio)}</span>}
      </td>
    </tr>
  );
}
