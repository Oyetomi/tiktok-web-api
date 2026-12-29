"use client";

import { InfoIcon, WarningCircleIcon } from "@phosphor-icons/react";
import { useState } from "react";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

export function Header({ section, title, children }: { section: string; title?: React.ReactNode; children?: React.ReactNode }) {
  return (
    <header className="flex h-11 shrink-0 items-center gap-2 border-b bg-panel px-4 text-md">
      {title ? (
        <>
          <span className="text-sm text-muted-foreground max-sm:hidden">{section}</span>
          <span className="text-faint max-sm:hidden">/</span>
          <h1 className="min-w-0 truncate font-medium">{title}</h1>
        </>
      ) : (
        <h1 className="font-medium">{section}</h1>
      )}
      <div className="ml-auto flex shrink-0 items-center gap-2">{children}</div>
    </header>
  );
}

/** The scrolling part of a screen. */
export function Page({ children }: { children: React.ReactNode }) {
  return (
    <div className="scrollbar-thin min-h-0 flex-1 overflow-y-auto">
      <div className="page-in mx-auto grid max-w-[1120px] grid-cols-[minmax(0,1fr)] gap-8 px-6 py-6 max-sm:px-4">{children}</div>
    </div>
  );
}

/** The small "i" next to a word that may need explaining. */
export function Info({ children }: { children: string }) {
  return (
    <Tooltip>
      <TooltipTrigger aria-label={children} className="inline-grid size-4 shrink-0 cursor-help place-items-center rounded-full text-subtle outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring">
        <InfoIcon className="size-3.5" />
      </TooltipTrigger>
      <TooltipContent className="max-w-64 leading-relaxed">{children}</TooltipContent>
    </Tooltip>
  );
}

export function Stats({ children }: { children: React.ReactNode }) {
  // The grid starts 17px early, so the first divider of every row is cut off and its text lines up with the page.
  return (
    <div className="overflow-hidden">
      <div className="-ml-[17px] grid grid-cols-[repeat(auto-fit,minmax(150px,1fr))] gap-y-5 *:border-l *:px-4">{children}</div>
    </div>
  );
}

export function Stat({ label, info, note, children }: { label: string; info?: string; note?: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <p className="flex items-center gap-1 text-xs text-muted-foreground">
        {label} {info && <Info>{info}</Info>}
      </p>
      <p className="mt-0.5 text-2xl leading-7 font-medium tracking-[-0.02em]">{children}</p>
      <p className="truncate text-xs text-subtle">{note}</p>
    </div>
  );
}

/** A picture from TikTok, or a plain tile when there is none or its link has expired. */
export function Picture({ src, className }: { src: string; className?: string }) {
  const [broken, setBroken] = useState("");
  if (!src || broken === src) return <span aria-hidden className={cn("block shrink-0 bg-accent", className)} />;
  // eslint-disable-next-line @next/next/no-img-element
  return <img src={src} alt="" loading="lazy" decoding="async" onError={() => setBroken(src)} className={cn("block shrink-0 bg-accent object-cover", className)} />;
}

export function Trouble({ title, hint, children }: { title: string; hint?: string; children?: React.ReactNode }) {
  return (
    <div role="alert" className="flex items-start gap-3 rounded-lg border bg-panel px-3.5 py-3">
      <WarningCircleIcon className="mt-0.5 size-4 shrink-0 text-gap" />
      <div className="min-w-0 flex-1 text-sm">
        <p className="font-medium">{title}</p>
        {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
      </div>
      {children}
    </div>
  );
}

export const linkClass = "rounded-[3px] outline-none hover:text-foreground hover:underline hover:decoration-faint hover:underline-offset-4 focus-visible:ring-2 focus-visible:ring-ring";
