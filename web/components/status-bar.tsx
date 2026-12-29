"use client";

import { MoonIcon, SunIcon } from "@phosphor-icons/react";
import { useTheme } from "next-themes";
import { useEffect, useState, useSyncExternalStore } from "react";
import { createPortal } from "react-dom";
import { DEMO } from "@/lib/demo";

const SLOT = "status-slot";
const never = () => () => {};
/** False while the page is being built, true in the browser. */
export const useInBrowser = () => useSyncExternalStore(never, () => true, () => false);

/** Show facts about the open screen in the bar at the bottom. */
export function StatusSlot({ children }: { children: React.ReactNode }) {
  const [el, setEl] = useState<HTMLElement | null>(null);
  useEffect(() => setEl(document.getElementById(SLOT)), []);
  return el ? createPortal(children, el) : null;
}

export function StatusBar() {
  const { resolvedTheme, setTheme } = useTheme();
  const dark = !useInBrowser() || resolvedTheme !== "light";
  return (
    <footer className="flex h-7 shrink-0 items-center gap-3 border-t bg-panel px-3 text-xs text-muted-foreground">
      <span className="flex items-center gap-2 whitespace-nowrap" title={DEMO ? "This demo never contacts TikTok." : "This app runs on your computer, reads public data, and never uses your login."}>
        <span className="size-1.5 rounded-full bg-ok" /> {DEMO ? "Saved examples" : "On this computer"}
      </span>
      <span id={SLOT} className="flex min-w-0 items-center gap-3 truncate border-l pl-3 empty:hidden" />
      <button type="button" onClick={() => setTheme(dark ? "light" : "dark")} className="ml-auto flex items-center gap-1.5 rounded-[4px] outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring">
        {dark ? <MoonIcon className="size-3.5" /> : <SunIcon className="size-3.5" />}
        {dark ? "Dark" : "Light"}
      </button>
    </footer>
  );
}
