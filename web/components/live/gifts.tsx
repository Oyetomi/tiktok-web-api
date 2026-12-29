"use client";

import { fmtInt, plural } from "@/lib/format";
import type { Gift, Giver } from "./state";

const empty = "px-3.5 py-5 text-center text-sm text-muted-foreground";

export function Gifts({ gifts, givers }: { gifts: Gift[]; givers: Record<string, Giver> }) {
  const top = Object.entries(givers)
    .sort(([, a], [, b]) => b.diamonds - a.diamonds || b.gifts - a.gifts)
    .slice(0, 5);
  const most = Math.max(...top.map(([, g]) => g.diamonds), 1);
  return (
    <div className="grid min-w-0 content-start gap-6">
      <div>
        <h2 className="mb-2.5 text-md font-medium">Top gifters</h2>
        <ol className="divide-y divide-grid-line rounded-lg border bg-panel">
          {top.map(([who, g]) => (
            <li key={who} className="flex items-center gap-3 px-3.5 py-2 text-sm">
              <span className="min-w-0 flex-1 truncate">{g.name}</span>
              <span className="h-1.5 w-20">
                <span className="block h-full min-w-0.5 rounded-r-[3px] bg-(--plot-1) transition-[width] duration-300" style={{ width: `${(100 * g.diamonds) / most}%` }} />
              </span>
              <span className="w-14 text-right font-mono text-xs" title={plural(g.gifts, "gift")}>
                {fmtInt(g.diamonds)}
              </span>
            </li>
          ))}
          {!top.length && <li className={empty}>No gifts since you joined.</li>}
        </ol>
      </div>
      {gifts.length > 0 && (
        <div>
          <h2 className="mb-2.5 text-md font-medium">Latest gifts</h2>
          <ol className="divide-y divide-grid-line rounded-lg border bg-panel">
            {gifts
              .slice(-6)
              .reverse()
              .map((g) => (
                <li key={g.id} className="flex items-baseline gap-2 px-3.5 py-2 text-sm">
                  <span className="min-w-0 flex-1 truncate text-muted-foreground">
                    {g.name} sent <span className="font-medium text-foreground">{g.gift}</span>
                    {g.count > 1 && ` ×${fmtInt(g.count)}`}
                  </span>
                  <span className="font-mono text-xs text-gold-ink">{fmtInt(g.diamonds)}</span>
                </li>
              ))}
          </ol>
        </div>
      )}
    </div>
  );
}
