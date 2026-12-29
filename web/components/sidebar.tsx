"use client";

import { BroadcastIcon, UserCircleIcon, XIcon } from "@phosphor-icons/react";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { NameForm } from "@/components/name-form";
import { Pill, useGlide } from "@/components/motion";
import { compact } from "@/lib/format";
import { forget, useRecent } from "@/lib/recent";
import { DEMO, EXAMPLES } from "@/lib/demo";
import { cn } from "@/lib/utils";

const item = "flex h-7 items-center gap-2 rounded-[5px] px-2 text-sm text-muted-foreground outline-none transition-colors hover:bg-sidebar-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring";

export function Sidebar() {
  const live = usePathname().startsWith("/live");
  const params = useSearchParams();
  const open = live ? null : (params.get("u") ?? EXAMPLES[0]?.username);
  const recent = useRecent();
  const { box, ...glide } = useGlide<HTMLElement>(live);

  const link = (href: string, label: string, Icon: typeof UserCircleIcon, active: boolean) => (
    <Link href={href} prefetch={false} data-glide={active || undefined} aria-current={active ? "page" : undefined} className={cn(item, "relative font-medium", active && "text-foreground")}>
      <Icon className="size-4" weight={active ? "fill" : "regular"} />
      {label}
    </Link>
  );

  return (
    <aside className="flex w-56 shrink-0 flex-col border-r bg-sidebar max-md:w-full max-md:flex-row max-md:items-center max-md:border-r-0 max-md:border-b">
      <div className="flex h-11 items-center border-b px-3.5 max-md:hidden">
        <Link href="/" prefetch={false} className="rounded-md text-xs font-semibold tracking-[0.1em] outline-none focus-visible:ring-2 focus-visible:ring-ring">
          TIKTOKRAPI
        </Link>
      </div>
      <div className="p-2.5 max-md:min-w-0 max-md:flex-1">
        <NameForm to={live ? "/live" : "/"} label={live ? "Find a LIVE" : "Find a creator"} shortcut />
      </div>
      <nav ref={box} className="relative space-y-px px-2.5 max-md:flex max-md:space-y-0 max-md:pl-0">
        <Pill {...glide} className="rounded-[5px] bg-sidebar-accent" />
        {link("/", "Creators", UserCircleIcon, !live)}
        {link("/live", "LIVE", BroadcastIcon, live)}
      </nav>
      {recent.length > 0 && (
        <div className="flex min-h-0 flex-1 flex-col max-md:hidden">
          <h2 className="mt-4 flex h-6 items-center px-4.5 text-xs text-subtle">{DEMO ? "Examples" : "Recent"}</h2>
          <ul className="scrollbar-thin min-h-0 flex-1 space-y-px overflow-y-auto px-2.5 pb-3">
            {recent.map((r) => (
              <li key={r.username} className="group relative">
                <Link href={`/?u=${r.username}`} prefetch={false} className={cn(item, open === r.username && "bg-sidebar-accent text-foreground")}>
                  <span className={cn("size-1.5 shrink-0 rounded-full", open === r.username ? "bg-foreground/70" : "bg-faint")} />
                  <span className="flex-1 truncate">{r.username}</span>
                  <span className={cn("font-mono text-2xs text-subtle", !DEMO && "group-focus-within:invisible group-hover:invisible")}>{compact(r.followers)}</span>
                </Link>
                {!DEMO && <button type="button" onClick={() => forget(r.username)} aria-label={`Remove ${r.username} from this list`} className="absolute top-1 right-1 grid size-5 place-items-center rounded-[4px] text-subtle opacity-0 outline-none group-hover:opacity-100 hover:text-foreground focus-visible:opacity-100 focus-visible:ring-2 focus-visible:ring-ring">
                  <XIcon className="size-3" />
                </button>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </aside>
  );
}
