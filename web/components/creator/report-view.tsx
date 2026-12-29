"use client";

import { ArrowUpRightIcon, SealCheckIcon } from "@phosphor-icons/react";
import { Picture, Stat, Stats, Trouble, linkClass } from "@/components/parts";
import type { Creator, Report } from "@/lib/api";
import { compact, day, percent, plural } from "@/lib/format";
import { cn } from "@/lib/utils";
import { Findings } from "./findings";
import { Patterns } from "./patterns";
import { PostsChart } from "./posts-chart";
import { PostsTable } from "./posts-table";
import { Reactions } from "./reactions";
import { Wall } from "./wall";
import { Week } from "./week";

export const ABOUT = {
  typical: "Half of these posts got more views than this, and half got less. Posts from the last two days are left out because they are still growing.",
  breakouts: "Posts with at least three times the typical views. TikTok doesn't say which views were paid for.",
  engagement: "Likes, comments, shares and saves for every 100 views, for the post in the middle.",
};

export function Profile({ creator: c, dot }: { creator: Creator; dot?: string }) {
  return (
    <section className="flex min-w-0 items-center gap-3">
      <Picture src={c.avatar} className="size-11 rounded-full" />
      <div className="min-w-0">
        <h2 className="flex items-center gap-1.5 text-lg leading-6 font-medium">
          {dot && <span className={cn("size-2 shrink-0 rounded-[2px]", dot)} />}
          <span className="truncate">{c.name}</span>
          {c.verified && <SealCheckIcon weight="fill" className="size-4 shrink-0 text-info" aria-label="Verified" />}
        </h2>
        <p className="truncate text-sm text-muted-foreground">
          <a href={c.url} target="_blank" rel="noreferrer" className={cn(linkClass, "inline-flex items-center gap-0.5")}>
            @{c.username} <ArrowUpRightIcon className="size-3" />
          </a>{" "}
          · {compact(c.followers)} followers · {plural(c.videos, "post")}
        </p>
      </div>
    </section>
  );
}

export function ReportView({ report }: { report: Report }) {
  const { creator: c, summary: s, posts, reactions } = report;
  return (
    <>
      <div className="grid gap-2">
        <Profile creator={c} />
        {c.bio && <p className="max-w-prose text-sm whitespace-pre-line text-muted-foreground">{c.bio}</p>}
      </div>
      {posts.length === 0 ? (
        c.videos > 0 ? (
          <Trouble title="TikTok didn't send any of their posts." hint="It's probably limiting your connection. Wait a few minutes, then read them again." />
        ) : (
          <p className="rounded-lg border bg-panel px-3.5 py-5 text-center text-sm text-muted-foreground">@{c.username} has no public posts to look at.</p>
        )
      ) : (
        <>
          <Findings report={report} />
          <section>
            <div className="mb-3 flex flex-wrap items-baseline justify-between gap-x-6">
              <h2 className="text-md font-medium">Latest {plural(s.posts, "post")}</h2>
              <p className="text-xs text-muted-foreground">Since {day(s.since)}</p>
            </div>
            <Stats>
              <Stat label="Typical views" info={ABOUT.typical} note={c.followers ? `${percent(s.typical_views / c.followers)} of their followers` : ""}>
                {compact(s.typical_views)}
              </Stat>
              <Stat label="Breakouts" info={ABOUT.breakouts} note={s.breakouts ? `about 1 in ${Math.round(s.posts / s.breakouts)} posts` : "no post stands out"}>
                {s.breakouts}
              </Stat>
              <Stat label="Engagement" info={ABOUT.engagement} note="reactions per view">
                {percent(s.engagement) || "Unknown"}
              </Stat>
              <Stat label="Posts a week" note={s.per_week ? "on average" : "too few posts to say"}>
                {s.per_week ?? "Unknown"}
              </Stat>
            </Stats>
            <PostsChart posts={posts} typical={s.typical_views} />
          </section>
          <Wall posts={posts} />
          {s.breakouts > 0 && s.breakouts < s.posts && (
            <Reactions
              title="What people do after watching"
              sides={[
                { name: "Breakouts", fill: "bg-(--plot-1)", of: (k) => reactions.find((r) => r.kind === k)!.breakouts },
                { name: "Other posts", fill: "bg-subtle", of: (k) => reactions.find((r) => r.kind === k)!.others },
              ]}
            />
          )}
          <Patterns report={report} />
          <Week posts={posts} />
          <PostsTable posts={posts} />
        </>
      )}
    </>
  );
}
