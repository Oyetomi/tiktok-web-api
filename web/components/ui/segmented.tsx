"use client";

import { useRef } from "react";
import { Pill, useGlide } from "@/components/motion";
import { cn } from "@/lib/utils";

/** Pick one of a few. Arrow keys move between them. */
export function Segmented<T extends string | number>({ label, value, options, onChange }: { label: string; value: T; options: readonly { value: T; label: string }[]; onChange: (v: T) => void }) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const { box, ...glide } = useGlide<HTMLDivElement>(value);
  const move = (i: number) => {
    const n = (i + options.length) % options.length;
    onChange(options[n].value);
    refs.current[n]?.focus();
  };
  return (
    <div ref={box} role="radiogroup" aria-label={label} className="relative inline-flex h-8 items-center gap-0.5 rounded-md border border-control-border bg-control p-0.5 shadow-control">
      <Pill {...glide} className="rounded-[4px] bg-background shadow-[0_0_0_1px_var(--border)]" />
      {options.map((o, i) => {
        const on = o.value === value;
        return (
          <button
            key={String(o.value)}
            ref={(el) => {
              refs.current[i] = el;
            }}
            type="button"
            role="radio"
            aria-checked={on}
            data-glide={on || undefined}
            tabIndex={on ? 0 : -1}
            onClick={() => onChange(o.value)}
            onKeyDown={(e) => {
              if (e.key === "ArrowRight" || e.key === "ArrowDown") {
                e.preventDefault();
                move(i + 1);
              } else if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
                e.preventDefault();
                move(i - 1);
              }
            }}
            className={cn(
              "relative h-full rounded-[4px] px-2.5 text-xs whitespace-nowrap text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring",
              on && "text-foreground",
            )}
          >
            {o.label}
          </button>
        );
      })}
    </div>
  );
}
