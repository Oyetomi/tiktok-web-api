import type { Report } from "@/lib/api";
import { compact, day, percent, times } from "@/lib/format";
import { logScale } from "@/components/creator/posts-chart";

const W = 1600;
const H = 900;
const M = 72;
// Always the dark theme, so every shared picture looks the same.
const C = { bg: "#0a0a0b", panel: "#0f0f11", line: "#1c1c1f", text: "#e4e4e7", muted: "#94969c", subtle: "#85878e", stem: "#2c2d31", gold: "#bd8a24", goldText: "#ecc56f", tile: "#1f1f23" };

const load = (src: string) =>
  new Promise<HTMLImageElement | null>((done) => {
    if (!src) return done(null);
    const img = new Image();
    img.crossOrigin = "anonymous"; // without this the browser refuses to save the picture
    img.onload = () => done(img);
    img.onerror = () => done(null);
    img.src = src;
  });

/** Draw a creator's report as one 1600 by 900 picture. */
export async function drawReport({ creator: c, summary: s, posts }: Report): Promise<Blob> {
  const top = posts.toSorted((a, b) => b.views - a.views).slice(0, 3);
  const family = getComputedStyle(document.body).fontFamily;
  const font = (size: number, weight = 400) => `${weight} ${size}px ${family}`;
  const [avatar, ...covers] = await Promise.all([load(c.avatar), ...top.map((p) => load(p.cover)), ...[400, 500, 600].map((w) => document.fonts.load(font(20, w)).then(() => null, () => null))]);

  const canvas = document.createElement("canvas");
  canvas.width = W;
  canvas.height = H;
  const g = canvas.getContext("2d")!;
  g.fillStyle = C.bg;
  g.fillRect(0, 0, W, H);

  const text = (t: string, x: number, y: number, size: number, { color = C.text, weight = 400, align = "left" as CanvasTextAlign, max = Infinity } = {}) => {
    g.font = font(size, weight);
    g.fillStyle = color;
    g.textAlign = align;
    let shown = t;
    if (g.measureText(t).width > max) {
      const chars = [...t]; // by character, so an emoji is never cut in half
      while (chars.length && g.measureText(`${chars.join("")}…`).width > max) chars.pop();
      shown = `${chars.join("").trimEnd()}…`;
    }
    g.fillText(shown, x, y);
    return g.measureText(shown).width;
  };
  const tile = (img: HTMLImageElement | null, x: number, y: number, w: number, h: number, r: number) => {
    g.save();
    g.beginPath();
    g.roundRect(x, y, w, h, r);
    g.clip();
    g.fillStyle = C.tile;
    g.fillRect(x, y, w, h);
    if (img) {
      const k = Math.max(w / img.naturalWidth, h / img.naturalHeight);
      const [iw, ih] = [img.naturalWidth * k, img.naturalHeight * k];
      g.drawImage(img, x + (w - iw) / 2, y + (h - ih) / 2, iw, ih);
    }
    g.restore();
  };

  // Who it is
  tile(avatar, M, M, 96, 96, 48);
  text(c.name, M + 120, M + 44, 40, { weight: 600, max: 640 });
  text(`@${c.username}  ·  ${compact(c.followers)} followers`, M + 120, M + 82, 24, { color: C.muted, max: 640 });

  // The numbers
  const facts: [string, string][] = [
    ["Typical views", compact(s.typical_views)],
    ["Breakouts", `${s.breakouts} of ${s.posts}`],
    ["Engagement", percent(s.engagement) || "Unknown"],
    ["Posts a week", s.per_week ? String(s.per_week) : "Unknown"],
  ];
  facts.forEach(([label, value], i) => {
    const x = M + i * 208;
    if (i) {
      g.fillStyle = C.line;
      g.fillRect(x - 22, 222, 2, 84);
    }
    text(label, x, 242, 21, { color: C.muted });
    text(value, x, 292, 40, { weight: 500 });
  });

  // Every post
  const [left, right, y0, y1] = [M + 72, 880, 404, 772];
  text(`Views of the latest ${s.posts} posts`, M, 372, 22, { weight: 500 });
  g.beginPath();
  g.arc(M + 366, 365, 7, 0, 7);
  g.fillStyle = C.gold;
  g.fill();
  text("3× the typical views or more", M + 382, 372, 20, { color: C.muted });
  const scale = logScale(posts.map((p) => p.views));
  const y = (v: number) => y1 - scale.at(v) * (y1 - y0);
  for (const t of scale.ticks) {
    g.fillStyle = C.line;
    g.fillRect(left, y(t), right - left, 1.5);
    text(compact(t), left - 16, y(t) + 7, 19, { color: C.subtle, align: "right" });
  }
  const base = y(s.typical_views);
  g.strokeStyle = C.muted;
  g.lineWidth = 2;
  g.setLineDash([8, 8]);
  g.beginPath();
  g.moveTo(left, base);
  g.lineTo(right, base);
  g.stroke();
  g.setLineDash([]);
  const items = [...posts].reverse();
  items.forEach((p, i) => {
    const x = left + ((right - left) / items.length) * (i + 0.5);
    g.strokeStyle = p.breakout ? C.gold : C.stem;
    g.globalAlpha = p.breakout ? 0.6 : 1;
    g.lineWidth = 2.5;
    g.beginPath();
    g.moveTo(x, base);
    g.lineTo(x, y(p.views));
    g.stroke();
    g.globalAlpha = 1;
    g.beginPath();
    g.arc(x, y(p.views), p.breakout ? 8 : 6, 0, 7);
    g.fillStyle = p.breakout ? C.gold : C.subtle;
    g.fill();
    g.strokeStyle = C.bg;
    g.lineWidth = 3;
    g.stroke();
  });
  text(day(s.since), left, y1 + 36, 19, { color: C.subtle });
  text(day(posts[0].created), right, y1 + 36, 19, { color: C.subtle, align: "right" });

  // The biggest posts
  const px = 968;
  text("Biggest posts", px, 108, 24, { weight: 500 });
  top.forEach((p, i) => {
    const py = 140 + i * 224;
    tile(covers[i], px, py, 150, 200, 10);
    text(compact(p.views), px + 178, py + 46, 38, { weight: 500 });
    text(`${times(p.ratio)} their typical post`, px + 178, py + 82, 22, { color: p.breakout ? C.goldText : C.muted });
    text(p.caption.replace(/\s+/g, " ") || "No caption", px + 178, py + 124, 21, { color: C.muted, max: W - M - px - 178 });
    text(day(p.created), px + 178, py + 158, 20, { color: C.subtle });
  });

  text("Made with tiktokrapi", M, H - 38, 20, { color: C.muted, weight: 500 });
  text("github.com/Oyetomi/tiktok-web-api", W - M, H - 38, 20, { color: C.subtle, align: "right" });
  return new Promise((done, fail) => canvas.toBlob((b) => (b ? done(b) : fail(new Error("no picture"))), "image/png"));
}
