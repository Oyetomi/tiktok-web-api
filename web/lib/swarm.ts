/** How far to move each dot up or down so dots of `size` don't hide each other, up to `limit`. */
export function swarm(xs: number[], size: number, limit: number): number[] {
  const out = xs.map(() => 0);
  const placed: { x: number; y: number }[] = [];
  const steps = [0];
  for (let d = size / 2; d <= limit; d += size / 2) steps.push(-d, d);
  for (const i of xs.map((_, n) => n).sort((a, b) => xs[a] - xs[b])) {
    const y = steps.find((s) => placed.every((p) => (p.x - xs[i]) ** 2 + (p.y - s) ** 2 >= size ** 2 - 0.01)) ?? 0;
    placed.push({ x: xs[i], y });
    out[i] = y;
  }
  return out;
}
