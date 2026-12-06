// Collision-aware node labels for the knowledge graph (sigma.js).
//
// Sigma's own label selection picks one node per grid cell from node positions only, and
// `forceLabel` nodes bypass it entirely, so long labels of nearby nodes were drawn on top of each
// other. Here every frame places labels greedily by priority (focus, sections, works, claims,
// entities; larger nodes first), to the right of the node or, failing that, left, below or above
// it, and skips any label that would still overlap a placed label, another node or an overlay panel.
// Zooming in frees space, so more labels appear; the hovered node shows a longer label.
import type Sigma from "sigma";
import type { Settings } from "sigma/settings";
import type { NodeDisplayData, PartialButFor } from "sigma/types";

export type Box = { x0: number; y0: number; x1: number; y1: number };
type LabelData = PartialButFor<NodeDisplayData, "x" | "y" | "size" | "label" | "color"> & { key?: string };

/** Priority above which a label is always drawn (the hovered or selected node). */
export const FORCED = 1e9;
const MAX_LABELS = 160;
const LABEL_GAP = 3; // px between node and label, as in sigma's default

export function overlaps(a: Box, b: Box): boolean {
  return a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1;
}

export type Candidate = {
  key: string; x: number; y: number; size: number; width: number; priority: number;
  /** May the label go above or below the node (centred) when both sides are taken? */
  vertical?: boolean;
};

export type Side = "right" | "left" | "below" | "above";
const SIDES: Side[] = ["right", "left", "below", "above"];

/** Box of the label text beside the node disc, in viewport pixels. */
export function labelBox(c: Candidate, labelSize: number, side: Side = "right"): Box {
  const half = labelSize * 0.65;
  const w = c.width + 4;
  if (side === "below" || side === "above") {
    const cy = c.y + (side === "below" ? 1 : -1) * (c.size + LABEL_GAP + half);
    return { x0: c.x - w / 2, y0: cy - half, x1: c.x + w / 2, y1: cy + half };
  }
  const x0 = side === "right" ? c.x + c.size + LABEL_GAP - 1 : c.x - c.size - LABEL_GAP + 1 - w;
  return { x0, y0: c.y - half, x1: x0 + w, y1: c.y + half };
}

function discBox(c: Candidate): Box {
  return { x0: c.x - c.size, y0: c.y - c.size, x1: c.x + c.size, y1: c.y + c.size };
}

/**
 * Greedy placement: highest priority first; a label is dropped when its text would overlap a
 * label already placed, another node's disc or one of the `obstacles` (overlay panels).
 */
export function placeLabels(
  candidates: Candidate[], labelSize: number, obstacles: Box[] = [], view = { width: Infinity, height: Infinity }, max = MAX_LABELS,
): Map<string, Side> {
  const sorted = [...candidates].sort((a, b) => b.priority - a.priority);
  const discs = candidates.map((c) => ({ key: c.key, box: discBox(c) }));
  const placed: Box[] = [];
  const shown = new Map<string, Side>();
  const free = (c: Candidate, box: Box) =>
    box.x0 >= 0 && box.x1 <= view.width && box.y0 >= 0 && box.y1 <= view.height &&
    !placed.some((b) => overlaps(b, box)) && !obstacles.some((b) => overlaps(b, box)) &&
    !discs.some((d) => d.key !== c.key && overlaps(d.box, box));
  for (const c of sorted) {
    if (c.priority >= FORCED) {
      // The hovered/selected node's tag is drawn on the right by drawHover
      placed.push(labelBox(c, labelSize, "right"));
      shown.set(c.key, "right");
      continue;
    }
    if (shown.size >= max) break;
    const side = SIDES.find((s) => (c.vertical || s === "right" || s === "left") && free(c, labelBox(c, labelSize, s)));
    if (!side) continue;
    placed.push(labelBox(c, labelSize, side));
    shown.set(c.key, side);
  }
  return shown;
}

type Colors = { text: string; halo: string; card: string };

/**
 * Returns label and hover drawing functions for sigma's settings, plus `attach`, to call once the
 * Sigma instance exists. `priority(node, data)` ranks labels; return `FORCED` to always show one.
 * `obstacles()` gives viewport boxes (e.g. overlay panels) that labels must not cover. Labels
 * centred above/below a node are only tried from `verticalMinPriority` up: in dense areas they
 * are ambiguous for small nodes.
 */
export function labelRenderer(
  priority: (node: string, data: NodeDisplayData) => number,
  colors: Colors,
  obstacles: () => Box[] = () => [],
  verticalMinPriority = 0,
) {
  let sigma: Sigma | null = null;
  let dirty = true;
  let shown = new Map<string, Side>();
  const widths = new Map<string, number>();

  const font = (s: Settings) => `${s.labelWeight} ${s.labelSize}px ${s.labelFont}`;
  const measure = (ctx: CanvasRenderingContext2D, text: string) => {
    let w = widths.get(text);
    if (w === undefined) { w = ctx.measureText(text).width; widths.set(text, w); }
    return w;
  };

  const compute = (ctx: CanvasRenderingContext2D, settings: Settings) => {
    if (!sigma) return new Map<string, Side>();
    const { width, height } = sigma.getDimensions();
    ctx.font = font(settings);
    const candidates: Candidate[] = [];
    sigma.getGraph().forEachNode((key) => {
      const d = sigma!.getNodeDisplayData(key);
      if (!d || d.hidden || !d.label) return;
      const p = sigma!.framedGraphToViewport(d);
      if (p.x < 0 || p.y < 0 || p.x > width || p.y > height) return;
      const pr = priority(key, d);
      candidates.push({ key, x: p.x, y: p.y, size: sigma!.scaleSize(d.size), width: measure(ctx, d.label), priority: pr, vertical: pr >= verticalMinPriority });
    });
    return placeLabels(candidates, settings.labelSize, obstacles(), { width, height });
  };

  const drawLabel = (ctx: CanvasRenderingContext2D, data: LabelData, settings: Settings) => {
    if (!data.label) return;
    if (dirty) { shown = compute(ctx, settings); dirty = false; }
    const side = data.key === undefined ? undefined : shown.get(data.key);
    if (!side) return;
    ctx.font = font(settings);
    const w = widths.get(data.label) ?? ctx.measureText(data.label).width;
    const half = settings.labelSize * 0.65;
    const x = side === "right" ? data.x + data.size + LABEL_GAP : side === "left" ? data.x - data.size - LABEL_GAP - w : data.x - w / 2;
    const dy = side === "below" ? data.size + LABEL_GAP + half : side === "above" ? -(data.size + LABEL_GAP + half) : 0;
    const y = data.y + dy + settings.labelSize / 3;
    // A thin paper-coloured halo keeps labels legible where they cross edges
    ctx.lineJoin = "round";
    ctx.lineWidth = 3;
    ctx.strokeStyle = colors.halo;
    ctx.strokeText(data.label, x, y);
    ctx.fillStyle = colors.text;
    ctx.fillText(data.label, x, y);
  };

  // Hovered and selected nodes: label on a card-coloured tag (sigma's default box is always white)
  const drawHover = (ctx: CanvasRenderingContext2D, data: LabelData, settings: Settings) => {
    ctx.font = font(settings);
    const pad = 3;
    const h = settings.labelSize + 2 * pad;
    const r = Math.max(data.size, h / 2) + 2;
    ctx.beginPath();
    ctx.arc(data.x, data.y, r, 0, Math.PI * 2);
    if (data.label) {
      const w = ctx.measureText(data.label).width;
      ctx.roundRect(data.x, data.y - h / 2, r + LABEL_GAP + w + 2 * pad, h, 4);
    }
    ctx.shadowColor = "rgba(0,0,0,0.18)";
    ctx.shadowBlur = 8;
    ctx.fillStyle = colors.card;
    ctx.fill();
    ctx.shadowBlur = 0;
    if (data.label) {
      ctx.fillStyle = colors.text;
      ctx.fillText(data.label, data.x + r + LABEL_GAP, data.y + settings.labelSize / 3);
    }
  };

  return {
    drawLabel,
    drawHover,
    attach(s: Sigma) {
      sigma = s;
      s.on("beforeRender", () => { dirty = true; });
      s.refresh();
    },
  };
}
