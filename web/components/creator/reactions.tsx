"use client";

import { BookmarkSimpleIcon, ChatCircleIcon, HeartIcon, ShareFatIcon } from "@phosphor-icons/react";
import type { Reaction } from "@/lib/api";
import { rate, times } from "@/lib/format";
import { cn } from "@/lib/utils";

const KINDS = {
  likes: { label: "Like it", icon: HeartIcon },
  comments: { label: "Comment", icon: ChatCircleIcon },
  shares: { label: "Share it", icon: ShareFatIcon },
  saves: { label: "Save it", icon: BookmarkSimpleIcon },
};

export interface Side {
  name: string;
  fill: string;
  of: (kind: Reaction["kind"]) => number | null;
}

function gap(a: number, b: number): string {
  const r = a / b;
  return r > 0.87 && r < 1.15 ? "about the same" : r > 1 ? `${times(r)} as often` : `${times(1 / r)} less often`;
}

/** Of every 1,000 views, how many led to each reaction. Each kind has its own scale: likes always win. */
export function Reactions({ title, sides, note }: { title: string; sides: Side[]; note?: string }) {
  return (
    <section>
      <div className="mb-3 flex flex-wrap items-baseline gap-x-4 gap-y-1">
        <h2 className="text-md font-medium">{title}</h2>
        <p className="text-sm text-muted-foreground">Out of every 1,000 views. {note}</p>
        <span className="flex gap-4 text-xs text-muted-foreground sm:ml-auto">
          {sides.map((s) => (
            <span key={s.name} className="inline-flex items-center gap-1.5">
              <span className={cn("size-2 rounded-[2px]", s.fill)} /> {s.name}
            </span>
          ))}
        </span>
      </div>
      <div className="grid gap-px overflow-hidden rounded-lg border bg-border sm:grid-cols-2 lg:grid-cols-4">
        {(Object.keys(KINDS) as Reaction["kind"][]).map((kind) => {
          const { label, icon: Icon } = KINDS[kind];
          const values = sides.map((s) => s.of(kind));
          const most = Math.max(...values.map((v) => v ?? 0), 0.01);
          const [a, b] = values;
          return (
            <div key={kind} className="bg-panel px-3.5 py-3">
              <h3 className="mb-2.5 flex items-center gap-1.5 text-sm font-medium">
                <Icon className="size-4 text-muted-foreground" /> {label}
                {a != null && b != null && b > 0 && a > 0 && <span className="ml-auto text-xs font-normal text-subtle">{gap(a, b)}</span>}
              </h3>
              <ul className="grid gap-1.5">
                {sides.map((s, i) => (
                  <li key={s.name} className="flex items-center gap-2.5">
                    <span className="sr-only">{s.name}</span>
                    <span className="h-2 flex-1">
                      <span className={cn("block h-full min-w-0.5 rounded-r-[4px]", s.fill)} style={{ width: `${(100 * (values[i] ?? 0)) / most}%` }} />
                    </span>
                    <span className="w-9 text-right font-mono text-xs">{values[i] == null ? "–" : rate(values[i]!)}</span>
                  </li>
                ))}
              </ul>
            </div>
          );
        })}
      </div>
    </section>
  );
}
