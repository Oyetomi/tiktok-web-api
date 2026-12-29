import saved from "@/demo/index.json";

/** The demo is the same app with saved examples. It never contacts TikTok. */
export const DEMO = process.env.NEXT_PUBLIC_DEMO === "1";
export const BASE = DEMO ? "/tiktok-web-api" : "";
export const REPO = "https://github.com/Oyetomi/tiktok-web-api";
export const ZONE = DEMO ? "UTC" : "your time zone";
export const EXAMPLES: { username: string; followers: number }[] = DEMO ? saved : [];
export const EXAMPLE_LIVE = "example";
