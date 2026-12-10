/**
 * @schema 2.11
 * @input count: number = 15
 * @input color: color = #1A1612
 * @input stroke: number = 0
 * @input seed: number = 1
 */
const count = Math.max(0, Math.floor(pencil.input.count));
const W = pencil.width;
const H = pencil.height;
const groups = Math.ceil(count / 5);
if (groups === 0) return [];

let s = pencil.input.seed * 9301 + 49297;
const rnd = () => {
  s = (s * 9301 + 49297) % 233280;
  return s / 233280;
};
const j = (a) => (rnd() - 0.5) * 2 * a;

const cols = Math.max(1, Math.min(groups, Math.ceil(Math.sqrt(groups * 1.6))));
const rows = Math.ceil(groups / cols);
const cellW = W / cols;
const cellH = H / rows;
const gh = Math.min(cellH * 0.8, cellW * 0.95);
const gw = gh * 0.78;
const sw = pencil.input.stroke > 0 ? pencil.input.stroke : Math.max(1.5, gh * 0.075);

const nodes = [];
for (let g = 0; g < groups; g++) {
  const marks = Math.min(5, count - g * 5);
  const r = Math.floor(g / cols);
  const c = g % cols;
  const inRow = r === rows - 1 ? groups - r * cols : cols;
  const rowOffset = ((cols - inRow) * cellW) / 2;
  const x0 = rowOffset + c * cellW + (cellW - gw) / 2 + j(cellW * 0.04);
  const y0 = r * cellH + (cellH - gh) / 2 + j(cellH * 0.04);
  const pad = sw;
  let d = "";
  for (let m = 0; m < Math.min(4, marks); m++) {
    const x = pad + (m + 0.5) * ((gw - 2 * pad) / 4);
    d += `M${(x + j(gw * 0.03)).toFixed(1)} ${(pad + j(gh * 0.04)).toFixed(1)} L${(x + j(gw * 0.05)).toFixed(1)} ${(gh - pad + j(gh * 0.04)).toFixed(1)} `;
  }
  if (marks === 5) {
    d += `M${(-gw * 0.04).toFixed(1)} ${(gh * 0.72 + j(gh * 0.05)).toFixed(1)} L${(gw * 1.04).toFixed(1)} ${(gh * 0.28 + j(gh * 0.05)).toFixed(1)}`;
  }
  nodes.push({
    type: "path",
    name: `Čárky ${g + 1}`,
    x: x0,
    y: y0,
    width: gw,
    height: gh,
    viewBox: [0, 0, gw, gh],
    geometry: d.trim(),
    stroke: pencil.input.color,
    strokeWidth: sw,
    strokeLinecap: "round",
    strokeLinejoin: "round",
    rotation: j(4),
  });
}
return nodes;
