"use client";

import { ArrowUpRightIcon, StopIcon } from "@phosphor-icons/react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useReducer, useState } from "react";
import { Num } from "@/components/motion";
import { NameForm } from "@/components/name-form";
import { Header, Page, Stat, Stats, Trouble } from "@/components/parts";
import { StatusSlot } from "@/components/status-bar";
import { Button, buttonVariants } from "@/components/ui/button";
import { followLive } from "@/lib/api";
import { compact, fmtInt, plural, span } from "@/lib/format";
import { DEMO, EXAMPLE_LIVE } from "@/lib/demo";
import { useRecent } from "@/lib/recent";
import { cn } from "@/lib/utils";
import { Chat } from "./chat";
import { Gifts } from "./gifts";
import { EMPTY, reduce } from "./state";
import { Timeline } from "./timeline";

export function LiveScreen() {
  const name = useSearchParams().get("u") ?? (DEMO ? EXAMPLE_LIVE : "");
  return name ? <Room key={name} name={name} /> : <Start />;
}

function Start() {
  const recent = useRecent();
  return (
    <>
      <Header section="LIVE" />
      <Page>
        <section className="mx-auto w-full max-w-lg pt-[12vh]">
          <h2 className="text-xl font-medium">Follow a LIVE as it happens</h2>
          <p className="mt-1 mb-5 text-sm text-muted-foreground">Chat, gifts, new followers and how many people are watching. The creator has to be LIVE right now. No login needed.</p>
          <NameForm to="/live" label="Username or profile link" action="Join" autoFocus />
          {recent.length > 0 && (
            <p className="mt-4 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-subtle">
              Recent
              {recent.slice(0, 4).map((r) => (
                <Link key={r.username} href={`/live?u=${r.username}`} prefetch={false} className="rounded-[3px] text-muted-foreground underline decoration-faint underline-offset-4 outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring">
                  {r.username}
                </Link>
              ))}
            </p>
          )}
        </section>
      </Page>
    </>
  );
}

function Room({ name }: { name: string }) {
  const [s, send] = useReducer(reduce, EMPTY);
  const [run, setRun] = useState(0);
  const [stopped, setStopped] = useState(false);
  const [now, setNow] = useState(0);
  const over = stopped || s.phase === "ended" || s.phase === "problem";

  useEffect(() => {
    document.title = `@${name} LIVE · tiktokrapi`;
  }, [name]);
  useEffect(() => {
    if (stopped) return;
    send({ type: "reset" });
    return followLive(name, (items, at = Date.now()) => send({ type: "items", items, at }));
  }, [name, run, stopped]);
  useEffect(() => {
    if (over) return;
    const tick = () => setNow(Date.now());
    tick();
    const t = setInterval(tick, 1000);
    return () => clearInterval(t);
  }, [over]);

  const again = () => (stopped ? setStopped(false) : setRun((n) => n + 1));
  const minutes = Math.min(1, Math.max(1 / 6, (now - s.since) / 60_000));
  const pace = Math.round(s.chatTimes.filter((t) => now - t < 60_000).length / minutes);
  const state = stopped ? "Stopped" : { joining: "Joining", live: "LIVE", paused: "Paused", reconnecting: "Reconnecting", ended: "Ended", problem: "Not connected" }[s.phase];
  const on = !stopped && s.phase === "live";

  return (
    <>
      <Header section="LIVE" title={`@${name}`}>
        <span role="status" className={cn("mr-1 flex items-center gap-1.5 text-xs", on ? "text-foreground" : "text-muted-foreground")}>
          <span className={cn("size-1.5 rounded-full", on ? "bg-ok" : over ? "bg-faint" : "animate-pulse bg-gold")} /> {state}
        </span>
        {!DEMO && (
          <a href={`https://www.tiktok.com/@${name}/live`} target="_blank" rel="noreferrer" className={cn(buttonVariants({ variant: "outline", size: "sm" }))}>
            <span className="max-sm:hidden">Watch on TikTok</span>
            <span className="sm:hidden">TikTok</span> <ArrowUpRightIcon />
          </a>
        )}
        {over ? (
          <Button size="sm" onClick={again}>
            Join again
          </Button>
        ) : (
          <Button variant="outline" size="sm" onClick={() => setStopped(true)}>
            <StopIcon /> Stop
          </Button>
        )}
      </Header>
      <Page>
        {s.phase === "problem" && <Trouble title={s.problem.title} hint={s.problem.hint} />}
        {s.phase === "ended" && <Trouble title="This LIVE has ended." hint="The numbers below stay here until you leave this page." />}
        {s.phase === "joining" && !stopped && (
          <p role="status" className="text-sm text-muted-foreground">
            Joining the LIVE of @{name}…
          </p>
        )}
        {s.since > 0 && (
          <>
            <section>
              <div className="mb-3 flex flex-wrap items-baseline justify-between gap-x-6">
                <h2 className="min-w-0 truncate text-md font-medium">{s.title || `@${name} is LIVE`}</h2>
                <p className="text-xs text-muted-foreground">
                  {s.started > 0 && `LIVE for ${span(now / 1000 - s.started)}, `}you joined {span((now - s.since) / 1000)} ago
                </p>
              </div>
              <Stats>
                <Stat label="Watching" note={`${compact(s.peak)} at most since you joined`}>
                  <Num value={s.watching} quiet />
                </Stat>
                <Stat label="Chat messages a minute" note={`${plural(s.messages, "message")} so far`}>
                  <Num value={pace} quiet />
                </Stat>
                <Stat label="Diamonds" info="What gifts are worth. Viewers buy coins, and gifts turn into diamonds for the creator." note={plural(s.giftCount, "gift")}>
                  <Num value={s.diamonds} />
                </Stat>
                <Stat label="New followers" note="since you joined">
                  <Num value={s.follows} />
                </Stat>
                <Stat label="Likes" note={`${compact(s.likes)} since you joined`}>
                  <Num value={s.totalLikes} quiet format={(n) => (n >= 100_000 ? compact(n) : fmtInt(n))} />
                </Stat>
              </Stats>
              <Timeline slices={s.slices} step={s.step} />
            </section>
            <section className="grid gap-8 pb-6 lg:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]">
              <Chat lines={s.chat} />
              <Gifts gifts={s.gifts} givers={s.givers} />
            </section>
          </>
        )}
      </Page>
      {s.since > 0 && (
        <StatusSlot>
          <span>{plural(s.events, "event")}</span>
          {s.phase === "reconnecting" && <span className="text-gold-ink">Connection lost, trying again</span>}
        </StatusSlot>
      )}
    </>
  );
}
