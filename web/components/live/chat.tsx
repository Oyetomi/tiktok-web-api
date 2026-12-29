"use client";

import { ArrowDownIcon } from "@phosphor-icons/react";
import { useLayoutEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { ChatLine } from "./state";

/** The chat, following the newest message until you scroll up to read. */
export function Chat({ lines }: { lines: ChatLine[] }) {
  const box = useRef<HTMLOListElement>(null);
  const [following, setFollowing] = useState(true);
  const newest = lines.at(-1)?.id;
  useLayoutEffect(() => {
    if (following && box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [newest, following]);
  return (
    <div className="min-w-0">
      <h2 className="mb-2.5 text-md font-medium">Chat</h2>
      <div className="relative">
        <ol
          ref={box}
          tabIndex={0}
          aria-label="Chat messages"
          onScroll={(e) => {
            const el = e.currentTarget;
            setFollowing(el.scrollHeight - el.scrollTop - el.clientHeight < 24);
          }}
          className="scrollbar-thin h-105 overflow-y-auto rounded-lg border bg-panel py-1.5 outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          {lines.map((l) => (
            <li key={l.id} className={cn("px-3.5 py-1 text-sm break-words", l.kind !== "chat" && "text-xs text-muted-foreground", l.earlier && "opacity-60")} title={l.earlier ? "Sent before you joined" : undefined}>
              <span className={cn("mr-1.5", l.kind === "chat" && "text-muted-foreground")}>{l.name}</span>
              <span className={l.kind === "follow" ? "text-ok" : undefined}>{l.text}</span>
            </li>
          ))}
          {!lines.length && <li className="px-3.5 py-5 text-center text-sm text-muted-foreground">New messages show up here.</li>}
        </ol>
        {!following && (
          <Button variant="outline" size="sm" className="absolute bottom-3 left-1/2 -translate-x-1/2" onClick={() => setFollowing(true)}>
            <ArrowDownIcon /> Newest
          </Button>
        )}
      </div>
    </div>
  );
}
