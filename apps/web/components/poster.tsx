// Vector key art used as a thumbnail until real frames exist: dusk sky, sun and a city skyline,
// as in the design moodboard. Deterministic per seed; decorative (the title carries meaning).
import type { AspectRatio } from "@/lib/studio/types";

const SKIES: [string, string][] = [
  ["#2b2350", "#c56a4a"],
  ["#14284a", "#5a4384"],
  ["#0d1631", "#ff7a45"],
  ["#1b2233", "#74d3ff"],
  ["#23173a", "#ffb45e"],
  ["#0f2a2c", "#5ee6d0"],
];

function hash(seed: string): number {
  let h = 2166136261;
  for (const char of seed) {
    h ^= char.charCodeAt(0);
    h = Math.imul(h, 16777619);
  }
  return h >>> 0;
}

export function Poster({
  seed,
  aspectRatio,
  className,
  caption,
}: {
  seed: string;
  aspectRatio: AspectRatio;
  className?: string;
  caption?: string;
}) {
  const h = hash(seed);
  const [top, bottom] = SKIES[h % SKIES.length] ?? SKIES[0]!;
  const portrait = aspectRatio === "9:16";
  const width = portrait ? 90 : 160;
  const height = portrait ? 160 : 90;
  const sunX = width * (0.3 + ((h >>> 4) % 40) / 100);
  const sunY = height * 0.55;
  const sunR = Math.min(width, height) * 0.22;
  const buildings = Array.from({ length: portrait ? 6 : 10 }, (_, i) => {
    const w = width / (portrait ? 6 : 10);
    const bh = height * (0.12 + (((h >>> (i + 2)) % 23) / 100) * 1.3);
    return { x: i * w, w: w * 0.92, h: bh };
  });
  const gradientId = `sky-${h.toString(36)}`;
  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      className={className}
      preserveAspectRatio="xMidYMid slice"
      aria-hidden="true"
      focusable="false"
    >
      <defs>
        <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={top} />
          <stop offset="100%" stopColor={bottom} />
        </linearGradient>
      </defs>
      <rect width={width} height={height} fill={`url(#${gradientId})`} />
      <circle cx={sunX} cy={sunY} r={sunR} fill="#ffb45e" opacity="0.85" />
      {buildings.map((b) => (
        <rect key={b.x} x={b.x} y={height - b.h} width={b.w} height={b.h} fill="#060810" />
      ))}
      {buildings.slice(0, 4).map((b, i) => (
        <rect
          key={`w-${b.x}`}
          x={b.x + b.w * 0.3}
          y={height - b.h + 4 + i}
          width={2}
          height={2}
          fill="#ff7a45"
        />
      ))}
      {caption && (
        <text
          x={width / 2}
          y={height - 6}
          textAnchor="middle"
          fontSize={portrait ? 5 : 4.5}
          fill="#edf0f7"
          fontFamily="var(--font-ui)"
        >
          {caption}
        </text>
      )}
    </svg>
  );
}
