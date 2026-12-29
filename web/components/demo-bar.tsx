import { GithubLogoIcon } from "@phosphor-icons/react/ssr";
import { buttonVariants } from "@/components/ui/button";
import { DEMO, REPO } from "@/lib/demo";
import { cn } from "@/lib/utils";

/** Says that this is the demo, and where to get the real thing. */
export function DemoBar() {
  if (!DEMO) return null;
  return (
    <div className="flex min-h-11 shrink-0 items-center gap-x-4 border-b bg-panel px-4 py-1.5 text-sm">
      <p className="min-w-0 text-muted-foreground">
        <span className="font-medium text-foreground">This is a demo with saved examples.</span> <span className="max-md:hidden">The app runs on your computer and works for any public creator or LIVE.</span>
      </p>
      <a href={`${REPO}#web-app`} className={cn(buttonVariants({ size: "sm" }), "ml-auto shrink-0")}>
        <GithubLogoIcon /> Get the app
      </a>
    </div>
  );
}
