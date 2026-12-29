"use client";

import { useState } from "react";
import { compact, fmtInt, length, plural } from "@/lib/format";
import { useWidth } from "@/lib/use-width";
import type { Slice } from "./state";

const LEFT = 56;
const RIGHT = 10;
const LINE = 150; // height of the viewers part
const CHAT = { top: LINE + 14, h: 34 };
const GIFTS = { top: LINE + 62, h: 30 };
const H = GIFTS.top + GIFTS.h;
const BIGGEST = 13;

/** Even steps that fit between the lowest and highest count. */
function linearTicks(lo: number, hi: number): number[] {
  const raw = Math.max(hi - lo, hi * 0.05, 4) / 3;
  const unit = 10 ** Math.floor(Math.log10(raw));
  const step = Math.max(1, unit * ([1, 2, 5, 10].find((m) => m * unit >= raw) ?? 10));
  const ticks = [Math.max(0, Math.floor(lo / step) * step)];
  while (ticks[ticks.length - 1] < hi || ticks.length < 3) ticks.push(ticks[ticks.length - 1] + step);
  return ticks;
}

/** Viewers, chat and gifts on one timeline, so you can see what a big moment was made of. */
export function Timeline({ slices, step }: { slices: Slice[]; step: number }) {
  const [box, width] = useWidth<HTMLDivElement>();
  const [on, setOn] = useState<number | null>(null);
  const counts = slices.map((s) => s.watching);
  const ticks = linearTicks(Math.min(...counts), Math.max(...counts));
  const [lo, hi] = [ticks[0], ticks[ticks.length - 1]];
  const columns = Math.max(slices.length, 30);
  const wide = Math.max(0, width - LEFT - RIGHT) / columns;
  const x = (i: number) => LEFT + wide * (i + 0.5);
  const y = (n: number) => 8 + (LINE - 16) * (1 - (n - lo) / (hi - lo));
  const chatty = Math.max(...slices.map((s) => s.messages), 4);
  const richest = Math.max(...slices.map((s) => s.diamonds), 100);
  const last = slices.length - 1;
  const biggest = Math.min(BIGGEST, Math.max(10, wide * 0.75));
  const at = on === null ? null : Math.min(on, last);
  const line = slices.map((s, i) => `${x(i)},${y(s.watching)}`).join(" ");
  if (last < 0) return null;
  return (
    <figure className="mt-7">
      <figcaption className="mb-2 text-xs text-muted-foreground">
        <span className="font-medium text-foreground">People watching</span>, with chat and gifts below. Bigger circles are bigger gifts.
      </figcaption>
      <div
        ref={box}
        className="relative"
        onPointerLeave={() => setOn(null)}
        onPointerMove={(e) => setOn(Math.max(0, Math.min(last, Math.floor((e.clientX - e.currentTarget.getBoundingClientRect().left - LEFT) / wide))))}
      >
        {width > 0 && (
          <svg width={width} height={H + 20} role="img" aria-label={`${fmtInt(slices[last].watching)} people are watching now.`} className="block">
            {ticks.map((t) => (
              <g key={t}>
                <line x1={LEFT} x2={width} y1={y(t)} y2={y(t)} className="stroke-grid-line" />
                <text x={LEFT - 10} y={y(t) + 4} textAnchor="end" className="fill-subtle text-2xs tabular">
                  {compact(t)}
                </text>
              </g>
            ))}
            {at !== null && <rect x={x(at) - Math.max(wide, 1) / 2} y={0} width={Math.max(wide, 1)} height={H} className="fill-foreground/8" />}
            <polyline points={line} fill="none" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" className="stroke-foreground" />
            <circle cx={x(at ?? last)} cy={y(slices[at ?? last].watching)} r={4.5} strokeWidth={2} className="fill-foreground stroke-background" />
            <text x={LEFT - 10} y={CHAT.top + CHAT.h - 2} textAnchor="end" className="fill-subtle text-2xs">
              Chat
            </text>
            <line x1={LEFT} x2={width} y1={CHAT.top + CHAT.h} y2={CHAT.top + CHAT.h} className="stroke-grid-line" />
            {slices.map((s, i) => {
              const h = (s.messages / chatty) * CHAT.h;
              return s.messages > 0 && <rect key={i} x={x(i) - Math.max(1, wide - 2) / 2} y={CHAT.top + CHAT.h - h} width={Math.max(1, wide - 2)} height={h} rx={Math.min(2, wide / 4)} className="fill-(--plot-2)" />;
            })}
            <text x={LEFT - 10} y={GIFTS.top + GIFTS.h / 2 + 4} textAnchor="end" className="fill-subtle text-2xs">
              Gifts
            </text>
            {slices.map(
              (s, i) => s.diamonds > 0 && <circle key={i} cx={x(i)} cy={GIFTS.top + GIFTS.h / 2} r={Math.max(2.5, biggest * Math.sqrt(s.diamonds / richest))} strokeWidth={1} className="fill-(--plot-1) stroke-background" fillOpacity={0.85} />,
            )}
            <text x={LEFT} y={H + 16} className="fill-subtle text-2xs">
              0:00
            </text>
            {x(last) > LEFT + 80 && (
              <text x={Math.min(x(last), width - 16)} y={H + 16} textAnchor="middle" className="fill-subtle text-2xs">
                {length((slices.length * step) / 1000)}
              </text>
            )}
          </svg>
        )}
        {at !== null && (
          <div className="pointer-events-none absolute z-10 w-40 rounded-md border border-control-border bg-popover px-3 py-2 text-xs shadow-overlay" style={{ left: x(at) + 14 + 160 > width ? x(at) - 174 : x(at) + 14, top: 8 }}>
            <p className="text-muted-foreground">After {length((at * step) / 1000)}</p>
            <p>
              <span className="font-medium">{fmtInt(slices[at].watching)}</span> <span className="text-muted-foreground">watching</span>
            </p>
            <p>
              <span className="font-medium">{slices[at].messages}</span> <span className="text-muted-foreground">{slices[at].messages === 1 ? "message" : "messages"}</span>
            </p>
            {slices[at].diamonds > 0 && <p className="text-gold-ink">{plural(slices[at].diamonds, "diamond")} in gifts</p>}
            {slices[at].follows > 0 && <p className="text-ok">{plural(slices[at].follows, "new follower")}</p>}
          </div>
        )}
      </div>
    </figure>
  );
}
