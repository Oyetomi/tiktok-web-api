"use client";

import { useState } from "react";
import { Picture } from "@/components/parts";
import { Button } from "@/components/ui/button";
import type { Post } from "@/lib/api";
import { compact, day, percent, plural, times } from "@/lib/format";

const FEW = 6;

/** The covers of the posts that did best, because that's what people scrolling saw first. */
export function Wall({ posts }: { posts: Post[] }) {
  const [more, setMore] = useState(false);
  const breakouts = posts.filter((p) => p.breakout);
  const best = (breakouts.length ? breakouts : posts).toSorted((a, b) => b.views - a.views);
  const all = breakouts.length ? best : best.slice(0, FEW);
  return (
    <section>
      <h2 className="text-md font-medium">{breakouts.length ? "Posts that took off" : "Biggest posts"}</h2>
      <p className="mb-3 text-sm text-muted-foreground">{breakouts.length ? `${plural(breakouts.length, "post")} got at least three times the typical views.` : "None of these got three times the typical views."}</p>
      <ul className="grid grid-cols-[repeat(auto-fill,minmax(150px,1fr))] gap-x-4 gap-y-5 max-sm:grid-cols-2">
        {all.slice(0, more ? undefined : FEW).map((p) => (
          <li key={p.id}>
            <a href={p.url} target="_blank" rel="noreferrer" className="group block rounded-lg outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background">
              <span className="relative block overflow-hidden rounded-lg">
                <Picture src={p.cover} className="aspect-[3/4] w-full transition-[filter] duration-200 group-hover:brightness-110" />
                <span className="absolute inset-x-0 bottom-0 flex items-end justify-between bg-linear-to-t from-black/80 to-transparent px-2.5 pt-10 pb-2 text-white">
                  <span className="text-lg leading-5 font-medium">{compact(p.views)}</span>
                  <span className="text-sm font-medium text-[#f3cf82]">{times(p.ratio)}</span>
                </span>
              </span>
              <span className="mt-2 line-clamp-2 text-sm leading-snug">{p.caption || <span className="text-subtle">No caption</span>}</span>
              <span className="mt-0.5 block text-xs text-subtle">
                {day(p.created)}, {percent(p.engagement)} engaged
              </span>
            </a>
          </li>
        ))}
      </ul>
      {all.length > FEW && (
        <Button variant="ghost" size="sm" className="mt-2" onClick={() => setMore(!more)}>
          {more ? "Show fewer" : `Show all ${all.length}`}
        </Button>
      )}
    </section>
  );
}
