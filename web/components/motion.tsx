"use client";

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { fmtInt } from "@/lib/format";
import { cn } from "@/lib/utils";

const still = () => document.hidden || window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/** A number that counts to its new value when it changes. It never counts up from zero on arrival. */
export function Num({ value, format = fmtInt, className, quiet }: { value: number; format?: (n: number) => string; className?: string; /** For numbers that change all the time: count, without a jump each time. */ quiet?: boolean }) {
  const [shown, setShown] = useState(value);
  const at = useRef(value);
  const steps = useRef(0);
  useEffect(() => {
    const from = at.current;
    if (from === value) return;
    steps.current += 1;
    if (still() || Math.abs(value - from) < 2) {
      at.current = value;
      setShown(value);
      return;
    }
    const start = performance.now();
    const ms = Math.min(700, 300 + Math.abs(value - from) * 10);
    let raf = requestAnimationFrame(function tick(now) {
      const p = Math.min(1, (now - start) / ms);
      at.current = p < 1 ? from + (value - from) * (1 - (1 - p) ** 3) : value;
      setShown(Math.round(at.current));
      if (p < 1) raf = requestAnimationFrame(tick);
    });
    return () => cancelAnimationFrame(raf);
  }, [value]);
  return (
    <span key={quiet ? 0 : steps.current} className={cn("inline-block tabular-nums", !quiet && steps.current > 0 && "swap-in", className)}>
      {format(shown)}
    </span>
  );
}

interface Spot {
  x: number;
  y: number;
  w: number;
  h: number;
}

/**
 * Follows the child marked data-glide, so one highlight slides between choices
 * instead of blinking from one to the next. The box must be `relative`.
 */
export function useGlide<T extends HTMLElement>(key: unknown) {
  const box = useRef<T>(null);
  const [spot, setSpot] = useState<Spot | null>(null);
  const [on, setOn] = useState(false);
  const [moves, setMoves] = useState(false); // the first time, it's simply there
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const place = () => {
      const t = el.querySelector<HTMLElement>("[data-glide]");
      setOn(!!t);
      if (!t) return;
      const n = { x: t.offsetLeft, y: t.offsetTop, w: t.offsetWidth, h: t.offsetHeight };
      setSpot((p) => (p && p.x === n.x && p.y === n.y && p.w === n.w && p.h === n.h ? p : n));
    };
    place();
    const ro = new ResizeObserver(place);
    ro.observe(el);
    for (const c of el.children) ro.observe(c);
    const raf = requestAnimationFrame(() => setMoves(true));
    return () => {
      ro.disconnect();
      cancelAnimationFrame(raf);
    };
  }, [key]);
  return { box, spot, on, moves };
}

const slide = "transition-[translate,width,height,opacity] duration-200 ease-out-strong";

/** The gold line under the open tab. */
export function TabLine({ spot, on, moves }: { spot: Spot | null; on: boolean; moves: boolean }) {
  if (!spot) return null;
  return <span aria-hidden className={cn("pointer-events-none absolute bottom-0 left-0 h-0.5 bg-gold", moves && slide, !on && "opacity-0")} style={{ width: spot.w, translate: `${spot.x}px 0` }} />;
}

/** The filled shape behind the chosen item of a menu or switch. */
export function Pill({ spot, on, moves, className }: { spot: Spot | null; on: boolean; moves: boolean; className?: string }) {
  if (!spot) return null;
  return <span aria-hidden className={cn("pointer-events-none absolute top-0 left-0", moves && slide, !on && "opacity-0", className)} style={{ width: spot.w, height: spot.h, translate: `${spot.x}px ${spot.y}px` }} />;
}
