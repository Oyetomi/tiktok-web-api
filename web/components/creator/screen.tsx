"use client";

import { ArrowsClockwiseIcon, ArrowsLeftRightIcon, ImageSquareIcon, XIcon } from "@phosphor-icons/react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { Header, Page, Trouble } from "@/components/parts";
import { NameForm } from "@/components/name-form";
import { StatusSlot } from "@/components/status-bar";
import { Button, buttonVariants } from "@/components/ui/button";
import { type Problem, type Report, getReport } from "@/lib/api";
import { DEMO, EXAMPLES } from "@/lib/demo";
import { day, plural, timeAgo } from "@/lib/format";
import { remember } from "@/lib/recent";
import { Compare } from "./compare";
import { ReportView } from "./report-view";
import { ShareDialog } from "./share";

const TRY = ["duolingo", "ryanair", "nasa", "nba"];

type Load = { key: string; reports?: Report[]; problem?: Problem };

/** Reads one or two creators, and keeps showing the old numbers while it refreshes. */
function useReports(names: string[]) {
  const key = names.join(" ");
  const [again, setAgain] = useState(0);
  const [load, setLoad] = useState<Load>({ key: "" });
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!key) return;
    const stop = new AbortController();
    setBusy(true);
    Promise.all(key.split(" ").map((n) => getReport(n, again > 0, stop.signal)))
      .then((reports) => {
        setLoad({ key, reports });
        for (const r of [...reports].reverse()) remember({ username: r.creator.username, followers: r.creator.followers });
      })
      .catch((problem) => !stop.signal.aborted && setLoad({ key, problem }))
      .finally(() => !stop.signal.aborted && setBusy(false));
    return () => stop.abort();
  }, [key, again]);
  return { ...(load.key === key ? load : { key }), busy, refresh: () => setAgain((n) => n + 1) } as Load & { busy: boolean; refresh: () => void };
}

export function CreatorScreen() {
  const params = useSearchParams();
  const router = useRouter();
  const a = params.get("u") ?? EXAMPLES[0]?.username ?? "";
  const b = a && params.get("vs") !== a ? (params.get("vs") ?? "") : "";
  const names = [a, b].filter(Boolean);
  const { reports, problem, busy, refresh } = useReports(names);
  const [comparing, setComparing] = useState(false);
  const [sharing, setSharing] = useState(false);

  useEffect(() => {
    document.title = `${a ? names.map((n) => `@${n}`).join(" and ") : "Creators"} · tiktokrapi`;
  });

  if (!a) return <Start />;

  const [first, second] = reports ?? [];
  return (
    <>
      <Header section="Creators" title={names.map((n) => `@${n}`).join(" and ")}>
        {first && DEMO && <span className="text-xs text-muted-foreground max-sm:hidden">Saved {day(first.read_at)}</span>}
        {first && !DEMO && (
          <Button variant="ghost" size="sm" onClick={refresh} disabled={busy} title="Read the latest numbers">
            <ArrowsClockwiseIcon className={busy ? "animate-spin" : undefined} />
            <span className="max-sm:hidden">{busy ? "Reading…" : `Updated ${timeAgo(first.read_at)}`}</span>
          </Button>
        )}
        {b ? (
          <Button variant="outline" size="sm" onClick={() => router.push(`/?u=${a}`)}>
            <XIcon /> <span className="max-sm:hidden">Stop comparing</span>
          </Button>
        ) : (
          <Button variant="outline" size="sm" onClick={() => setComparing(!comparing)} aria-expanded={comparing}>
            <ArrowsLeftRightIcon /> <span className="max-sm:hidden">Compare</span>
          </Button>
        )}
        {!b && (
          <Button variant={DEMO ? "outline" : "default"} size="sm" onClick={() => setSharing(true)} disabled={!first?.posts.length}>
            <ImageSquareIcon /> <span className="max-sm:hidden">Save picture</span>
          </Button>
        )}
      </Header>
      {comparing && !b && (
        <div className="flex items-center gap-3 border-b bg-panel px-4 py-2 text-sm">
          <span className="text-muted-foreground max-sm:hidden">Compare @{a} with</span>
          {DEMO ? (
            EXAMPLES.filter((e) => e.username !== a).map((e) => (
              <Link key={e.username} href={`/?u=${a}&vs=${e.username}`} prefetch={false} onClick={() => setComparing(false)} className={buttonVariants({ variant: "outline", size: "sm" })}>
                @{e.username}
              </Link>
            ))
          ) : (
            <NameForm to="/" param="vs" keep={{ u: a }} label="Another creator" action="Compare" autoFocus onDone={() => setComparing(false)} className="w-full max-w-sm" />
          )}
        </div>
      )}
      {DEMO && (
        <nav aria-label="Examples" className="flex gap-1 overflow-x-auto border-b px-2 py-1.5 text-sm md:hidden">
          {EXAMPLES.map((e) => (
            <Link key={e.username} href={`/?u=${e.username}`} prefetch={false} aria-current={names[0] === e.username ? "page" : undefined} className="rounded-[5px] px-2 py-1 text-muted-foreground outline-none focus-visible:ring-2 focus-visible:ring-ring aria-[current]:bg-accent aria-[current]:text-foreground">
              @{e.username}
            </Link>
          ))}
        </nav>
      )}
      <Page key={names.join()}>
        {problem ? (
          <Trouble title={problem.message} hint={problem.hint}>
            {!DEMO && (
              <Button variant="outline" size="sm" onClick={refresh} disabled={busy}>
                {busy ? "Trying…" : "Try again"}
              </Button>
            )}
          </Trouble>
        ) : !first ? (
          <Loading names={names} />
        ) : second ? (
          <Compare a={first} b={second} />
        ) : (
          <ReportView report={first} />
        )}
      </Page>
      {first && (
        <StatusSlot>
          <span>{plural(reports!.reduce((n, r) => n + r.posts.length, 0), "post")} read</span>
        </StatusSlot>
      )}
      {first && <ShareDialog report={first} open={sharing} onOpenChange={setSharing} />}
    </>
  );
}

function Start() {
  return (
    <>
      <Header section="Creators" />
      <Page>
        <section className="mx-auto w-full max-w-lg pt-[12vh]">
          <h2 className="text-xl font-medium">See what works for any creator</h2>
          <p className="mt-1 mb-5 text-sm text-muted-foreground">Which posts took off, when they post, and what those posts have in common. Public accounts only, no login needed.</p>
          <NameForm to="/" label="Username or profile link" action="Look up" autoFocus />
          <p className="mt-4 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-subtle">
            Try
            {TRY.map((n) => (
              <Link key={n} href={`/?u=${n}`} prefetch={false} className="rounded-[3px] text-muted-foreground underline decoration-faint underline-offset-4 outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring">
                {n}
              </Link>
            ))}
          </p>
        </section>
      </Page>
    </>
  );
}

function Loading({ names }: { names: string[] }) {
  const bar = "animate-pulse rounded-[5px] bg-accent";
  return (
    <div className="grid gap-8" aria-busy>
      <p role="status" className="text-sm text-muted-foreground">
        Reading the latest posts from {names.map((n) => `@${n}`).join(" and ")}…
      </p>
      <div className="flex items-center gap-3">
        <span className={`${bar} size-11 rounded-full`} />
        <span className="grid gap-2">
          <span className={`${bar} h-4 w-40`} />
          <span className={`${bar} h-3 w-64`} />
        </span>
      </div>
      <span className={`${bar} h-16 w-full`} />
      <span className={`${bar} h-56 w-full`} />
    </div>
  );
}
