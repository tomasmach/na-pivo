export type TallyStroke = { x1: number; y1: number; x2: number; y2: number; group: number };

export type TallyLayout = { strokes: TallyStroke[]; strokeWidth: number; groups: number };

/** Mulberry32: the same count always draws the same tally. */
export function seeded(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/**
 * A barman's tally for `count` beers inside a `width` x `height` box: groups of
 * five (four uprights and a stroke across) in a grid of `ceil(sqrt(groups * 1.6))`
 * columns, the last row centred, every mark a little off like a real pen.
 */
export function tallyLayout(count: number, width: number, height: number): TallyLayout {
  const total = Math.max(0, Math.floor(count));
  const groups = Math.ceil(total / 5);
  if (groups === 0 || width <= 0 || height <= 0) return { strokes: [], strokeWidth: 0, groups: 0 };

  const cols = Math.min(groups, Math.max(1, Math.ceil(Math.sqrt(groups * 1.6))));
  const rows = Math.ceil(groups / cols);
  const cellW = width / cols;
  const cellH = Math.min(height / rows, cellW * 1.25);
  const top = (height - cellH * rows) / 2;
  const groupW = cellW * 0.74;
  const markH = cellH * 0.72;
  const strokeWidth = Math.max(2.5, Math.min(groups === 1 ? 20 : 13, cellW * 0.085));
  const random = seeded(total * 7919 + 17);
  const jitter = (amount: number) => (random() * 2 - 1) * amount;

  const strokes: TallyStroke[] = [];
  for (let g = 0; g < groups; g++) {
    const row = Math.floor(g / cols);
    const inRow = row === rows - 1 ? groups - row * cols : cols;
    const left = (width - inRow * cellW) / 2 + (g - row * cols) * cellW + (cellW - groupW) / 2 + jitter(cellW * 0.03);
    const cy = top + row * cellH + cellH / 2 + jitter(cellH * 0.04);
    const marks = Math.min(5, total - g * 5);
    const uprights = Math.min(4, marks);
    const gap = groupW / 4.6;
    for (let i = 0; i < uprights; i++) {
      const x = left + gap * (i + 0.8) + jitter(gap * 0.12);
      const lean = jitter(markH * 0.05);
      strokes.push({
        x1: x + lean,
        y1: cy - markH / 2 + jitter(markH * 0.06),
        x2: x - lean,
        y2: cy + markH / 2 + jitter(markH * 0.06),
        group: g,
      });
    }
    if (marks === 5) {
      strokes.push({
        x1: left - groupW * 0.04,
        y1: cy + markH * (0.2 + jitter(0.05)),
        x2: left + groupW * 1.04,
        y2: cy - markH * (0.2 + jitter(0.05)),
        group: g,
      });
    }
  }
  return { strokes, strokeWidth, groups };
}

export function strokeLength(s: TallyStroke): number {
  return Math.hypot(s.x2 - s.x1, s.y2 - s.y1);
}
