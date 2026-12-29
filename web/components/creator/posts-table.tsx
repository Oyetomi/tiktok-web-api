"use client";

import { CaretDownIcon, CaretUpIcon, PushPinIcon } from "@phosphor-icons/react";
import { useState } from "react";
import { Picture } from "@/components/parts";
import { Button } from "@/components/ui/button";
import type { Post } from "@/lib/api";
import { compact, day, length, percent, plural, times } from "@/lib/format";
import { cn } from "@/lib/utils";

type Key = "views" | "ratio" | "engagement" | "likes" | "comments" | "shares" | "saves" | "created";
const COLUMNS: { key: Key; label: string; show: (p: Post) => string; wide?: boolean }[] = [
  { key: "views", label: "Views", show: (p) => compact(p.views) },
  { key: "ratio", label: "vs typical", show: (p) => times(p.ratio) },
  { key: "engagement", label: "Engagement", show: (p) => percent(p.engagement) },
  { key: "likes", label: "Likes", show: (p) => compact(p.likes), wide: true },
  { key: "comments", label: "Comments", show: (p) => compact(p.comments), wide: true },
  { key: "shares", label: "Shares", show: (p) => compact(p.shares), wide: true },
  { key: "saves", label: "Saves", show: (p) => compact(p.saves), wide: true },
  { key: "created", label: "Posted", show: (p) => day(p.created) },
];
const FEW = 8;

/** All the numbers, sortable. */
export function PostsTable({ posts }: { posts: Post[] }) {
  const [sort, setSort] = useState<{ key: Key; up: boolean }>({ key: "created", up: false });
  const [more, setMore] = useState(false);
  const rows = posts.toSorted((a, b) => ((a[sort.key] ?? 0) - (b[sort.key] ?? 0)) * (sort.up ? 1 : -1));

  return (
    <section className="pb-6">
      <h2 className="mb-1 text-md font-medium">Every post</h2>
      <div className="scrollbar-thin overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="text-xs text-muted-foreground">
              <th className="border-b py-2 pr-3.5 text-left font-medium">Post</th>
              {COLUMNS.map((c) => {
                const active = sort.key === c.key;
                return (
                  <th key={c.key} aria-sort={active ? (sort.up ? "ascending" : "descending") : undefined} className={cn("w-0 border-b py-2 pl-5 text-right font-medium whitespace-nowrap", c.wide && "max-lg:hidden")}>
                    <button type="button" onClick={() => setSort({ key: c.key, up: active ? !sort.up : false })} className={cn("inline-flex items-center gap-1 rounded-[3px] outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring", active && "text-foreground")}>
                      {active && (sort.up ? <CaretUpIcon className="size-3" /> : <CaretDownIcon className="size-3" />)}
                      {c.label}
                    </button>
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody>
            {rows.slice(0, more ? undefined : FEW).map((p) => (
              <tr key={p.id} className="group relative border-b border-grid-line hover:bg-row-hover">
                <td className="max-w-0 min-w-44 py-1.5 pr-3.5">
                  <a href={p.url} target="_blank" rel="noreferrer" className="flex items-center gap-3 rounded-[4px] outline-none after:absolute after:inset-0 focus-visible:ring-2 focus-visible:ring-ring">
                    <Picture src={p.cover} className="h-10 w-7.5 rounded-[3px]" />
                    <span className="min-w-0">
                      <span className="block truncate">{p.caption || <span className="text-subtle">No caption</span>}</span>
                      <span className="flex items-center gap-1.5 truncate text-xs text-subtle">
                        {p.pinned && <PushPinIcon className="size-3 shrink-0" aria-label="Pinned" />}
                        {p.photos ? plural(p.photos, "photo") : length(p.seconds)}
                        {p.fresh && <span className="text-info">Still new</span>}
                        {p.sound && <span className="truncate">{p.sound}</span>}
                      </span>
                    </span>
                  </a>
                </td>
                {COLUMNS.map((c) => (
                  <td key={c.key} className={cn("py-1.5 pl-5 text-right font-mono text-xs whitespace-nowrap", c.wide && "max-lg:hidden", c.key === "ratio" ? (p.breakout ? "text-gold-ink" : "text-muted-foreground") : c.key === "created" && "font-sans text-muted-foreground")}>
                    {c.show(p)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {rows.length > FEW && (
        <Button variant="ghost" size="sm" className="mt-2" onClick={() => setMore(!more)}>
          {more ? "Show fewer" : `Show all ${rows.length}`}
        </Button>
      )}
    </section>
  );
}
