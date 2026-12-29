"use client";

import { MagnifyingGlassIcon } from "@phosphor-icons/react";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Kbd } from "@/components/ui/kbd";
import { toUsername } from "@/lib/format";
import { cn } from "@/lib/utils";

/** One field that takes a username or a profile link and opens it. */
export function NameForm({ to, label, action, shortcut, param = "u", keep, autoFocus, onDone, className }: { to: string; label: string; /** Text for a button beside the field. */ action?: string; /** ⌘K jumps here. */ shortcut?: boolean; param?: string; keep?: Record<string, string>; autoFocus?: boolean; onDone?: () => void; className?: string }) {
  const router = useRouter();
  const input = useRef<HTMLInputElement>(null);
  const [text, setText] = useState("");

  useEffect(() => {
    if (!shortcut) return;
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        input.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [shortcut]);

  return (
    <form
      className={cn("flex gap-2", className)}
      onSubmit={(e) => {
        e.preventDefault();
        const name = toUsername(text);
        if (!name) return input.current?.focus();
        setText("");
        input.current?.blur();
        router.push(`${to}?${new URLSearchParams({ ...keep, [param]: name })}`);
        onDone?.();
      }}
    >
      <label className="flex h-8 min-w-0 flex-1 cursor-text items-center gap-2 rounded-md border border-control-border bg-control pr-1.5 pl-2.5 text-sm shadow-control focus-within:border-ring focus-within:ring-2 focus-within:ring-ring/40">
        <MagnifyingGlassIcon className="size-3.5 shrink-0 text-subtle" />
        <input ref={input} value={text} onChange={(e) => setText(e.target.value)} aria-label={label} placeholder={label} autoFocus={autoFocus} autoComplete="off" autoCapitalize="none" spellCheck={false} enterKeyHint="go" className="w-full min-w-0 bg-transparent outline-none placeholder:text-subtle max-md:text-lg" />
        {shortcut && (
          <span className="flex gap-1 max-md:hidden">
            <Kbd>⌘</Kbd>
            <Kbd>K</Kbd>
          </span>
        )}
      </label>
      {action && <Button type="submit">{action}</Button>}
    </form>
  );
}
