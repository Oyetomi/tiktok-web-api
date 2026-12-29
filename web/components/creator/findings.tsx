import type { PatternKey, Reaction, Report } from "@/lib/api";
import { DEMO } from "@/lib/demo";
import { compact, times } from "@/lib/format";
import { clock, usualHours } from "@/lib/habit";

const DO: Record<Reaction["kind"], [string, string]> = { likes: ["like", "likes"], comments: ["comment on", "comments"], shares: ["share", "shares"], saves: ["save", "saves"] };

const NAME: Record<PatternKey, (group: string) => string> = {
  time: (g) => `Posts from ${g}`,
  weekday: (g) => `${g} posts`,
  length: (g) => (g === "Photos" ? "Photo posts" : /^(Under|Over)/.test(g) ? `Posts ${g.toLowerCase()}` : `Posts of ${g}`),
  sound: (g) => (g === "Original sound" ? "Posts with original sound" : `Posts with “${g}”`),
  hashtag: (g) => `Posts with ${g}`,
};
const CUT: [PatternKey, string][] = [["time", "time of day"], ["weekday", "weekday"], ["length", "length"]];

/** With fewer posts than this, a habit or a pattern is a guess. */
const ENOUGH = 10;

/** The report in a few sentences. A difference is only named when it's unlikely to be luck. */
export function findings({ summary: s, posts, reactions, patterns }: Report): [string, string][] {
  if (s.posts < ENOUGH) return [];
  const out: [string, string][] = [];
  const top = posts.reduce((a, b) => (b.views > a.views ? b : a));
  const biggest = `The biggest got ${compact(top.views)} views, ${times(top.ratio)} the usual.`;
  if (s.breakouts > 0) out.push([`About 1 in ${Math.round(s.posts / s.breakouts)} posts takes off.`, biggest]);
  else if (s.typical_views > 0) out.push(["No recent post took off.", biggest]);

  const [loved] = reactions.filter((r) => r.verdict === "better" && r.others).sort((a, b) => b.breakouts! / b.others! - a.breakouts! / a.others!);
  if (loved) out.push([`People ${DO[loved.kind][0]} the big ones more.`, `Posts that take off get ${times(loved.breakouts! / loved.others!)} the ${DO[loved.kind][1]} per view.`]);

  const clear = (Object.keys(patterns) as PatternKey[]).flatMap((cut) => patterns[cut].filter((g) => g.ratio).map((g) => ({ ...g, title: NAME[cut](g.name) })));
  const [better] = clear.filter((g) => g.verdict === "better").sort((a, b) => b.ratio! - a.ratio!);
  const [worse] = clear.filter((g) => g.verdict === "worse").sort((a, b) => a.ratio! - b.ratio!);
  if (better) out.push([`${better.title} do better.`, `They get ${times(better.ratio!)} the views of the rest.`]);
  if (worse) out.push([`${worse.title} do worse.`, `They get ${times(worse.ratio!)} the views of the rest.`]);

  const flat = CUT.filter(([cut]) => patterns[cut].filter((g) => g.verdict === "same").length > 1 && !patterns[cut].some((g) => g.verdict === "better" || g.verdict === "worse")).map(([, word]) => word);
  if (flat.length) {
    const words = flat.length > 1 ? `${flat.slice(0, -1).join(", ")} and ${flat.at(-1)}` : flat[0];
    out.push([`${words[0].toUpperCase()}${words.slice(1)} ${flat.length > 1 ? "make" : "makes"} no clear difference.`, `At least not in these ${s.posts} posts.`]);
  }

  const habit = usualHours(posts);
  if (s.per_week && s.per_week >= 1) out.push([`They post about ${Math.round(s.per_week)} ${Math.round(s.per_week) === 1 ? "time" : "times"} a week,`, habit ? `mostly between ${clock(habit.from)} and ${clock(habit.to)}${DEMO ? " UTC" : ""}.` : "at all hours."]);
  return out;
}

export function Findings({ report }: { report: Report }) {
  const all = findings(report);
  if (!all.length) return null;
  return (
    <section>
      <h2 className="mb-3 text-md font-medium">What stands out</h2>
      <ul className="grid gap-x-10 gap-y-3 text-md leading-snug sm:grid-cols-2">
        {all.map(([main, more]) => (
          <li key={main} className="border-l-2 border-(--plot-1) pl-3 text-muted-foreground">
            <span className="font-medium text-foreground">{main}</span> {more}
          </li>
        ))}
      </ul>
    </section>
  );
}
