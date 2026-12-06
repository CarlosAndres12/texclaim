/**
 * Layered top-to-bottom layout of the dependency graph (claims only): premises above the
 * statements that rest on them. No dependency: a small Sugiyama-style pass.
 *
 * 1. Cycles: an iterative DFS in document order marks back edges; those are drawn on the side and
 *    do not take part in layering. Tarjan's strongly connected components mark every node and
 *    edge that sits on a cycle.
 * 2. Layers: longest path from the premises (Kahn order); a node with no premise is then moved
 *    down to just above its highest dependent, so a premise used only by a late conclusion does not
 *    float at the top.
 * 3. Order inside a layer: document order first, then barycentre sweeps (down, up, …) over the
 *    positions of each node's neighbours.
 * 4. Each connected component is laid out on its own; a layer wider than `perRow` wraps onto more
 *    rows of the same band. Components are packed in shelves; claims without links share a grid
 *    at the end.
 *
 * Linear in nodes and edges per sweep; 300+ claims take a few milliseconds.
 */

export interface LayoutEdge {
  id: string;
  /** the statement rested on: drawn above */
  premise: string;
  /** the statement that rests on it: drawn below */
  dependent: string;
}

export interface PlacedNode {
  key: string;
  x: number;
  y: number;
  layer: number;
  /** index of the visual row within the component (wrapped layers take several) */
  row: number;
  comp: number;
  cycle: boolean;
}

export interface PlacedEdge extends LayoutEdge {
  /** drawn against the flow (closes a cycle) */
  back: boolean;
  /** on a cycle (both ends in the same strongly connected component) */
  cycle: boolean;
}

export interface Layout {
  nodes: Map<string, PlacedNode>;
  edges: PlacedEdge[];
  width: number;
  height: number;
  /** keys of each visual row of each component, left to right (keyboard navigation) */
  rows: string[][];
}

export interface LayoutOptions {
  nodeW: number;
  nodeH: number;
  gapX: number;
  gapY: number;
  /** most nodes side by side in one row before a layer wraps */
  perRow: number;
  /** shelf width used to pack components (at least; widened to match `aspect`) */
  maxWidth: number;
  /** width / height of the view the layout is shown in: components are packed to match it */
  aspect?: number;
  sweeps?: number;
}

export const DEFAULT_LAYOUT: LayoutOptions = { nodeW: 208, nodeH: 66, gapX: 26, gapY: 64, perRow: 10, maxWidth: 1200, sweeps: 6, aspect: 1.6 };

/** `keys` in document order; edges whose ends are not both in `keys` are ignored. */
export function layoutDeps(keys: string[], edgesIn: LayoutEdge[], opt: LayoutOptions = DEFAULT_LAYOUT): Layout {
  const n = keys.length;
  const idx = new Map(keys.map((k, i) => [k, i]));
  const edges = edgesIn.filter((e) => e.premise !== e.dependent && idx.has(e.premise) && idx.has(e.dependent));
  const out: number[][] = Array.from({ length: n }, () => []);
  const outEdge: number[][] = Array.from({ length: n }, () => []);
  for (let i = 0; i < edges.length; i++) {
    const a = idx.get(edges[i].premise)!, b = idx.get(edges[i].dependent)!;
    out[a].push(b);
    outEdge[a].push(i);
  }

  // 1a. back edges: iterative DFS from each node in document order
  const back = new Array<boolean>(edges.length).fill(false);
  const state = new Uint8Array(n); // 0 new, 1 on stack, 2 done
  for (let s = 0; s < n; s++) {
    if (state[s]) continue;
    const stack: [number, number][] = [[s, 0]];
    state[s] = 1;
    while (stack.length) {
      const top = stack[stack.length - 1];
      const [v, i] = top;
      if (i < outEdge[v].length) {
        top[1]++;
        const ei = outEdge[v][i], w = out[v][i];
        if (state[w] === 1) back[ei] = true;
        else if (state[w] === 0) { state[w] = 1; stack.push([w, 0]); }
      } else {
        state[v] = 2;
        stack.pop();
      }
    }
  }

  // 1b. strongly connected components (iterative Tarjan)
  const scc = new Int32Array(n).fill(-1);
  const sccSize: number[] = [];
  {
    const index = new Int32Array(n).fill(-1), low = new Int32Array(n), onStack = new Uint8Array(n);
    const st: number[] = [];
    let counter = 0;
    for (let s = 0; s < n; s++) {
      if (index[s] !== -1) continue;
      const work: [number, number][] = [[s, 0]];
      index[s] = low[s] = counter++; st.push(s); onStack[s] = 1;
      while (work.length) {
        const top = work[work.length - 1];
        const [v, i] = top;
        if (i < out[v].length) {
          top[1]++;
          const w = out[v][i];
          if (index[w] === -1) { index[w] = low[w] = counter++; st.push(w); onStack[w] = 1; work.push([w, 0]); }
          else if (onStack[w]) low[v] = Math.min(low[v], index[w]);
        } else {
          work.pop();
          if (work.length) { const p = work[work.length - 1][0]; low[p] = Math.min(low[p], low[v]); }
          if (low[v] === index[v]) {
            const id = sccSize.length;
            let size = 0, w: number;
            do { w = st.pop()!; onStack[w] = 0; scc[w] = id; size++; } while (w !== v);
            sccSize.push(size);
          }
        }
      }
    }
  }
  const inCycle = (v: number) => sccSize[scc[v]] > 1;

  // forward adjacency (DAG)
  const down: number[][] = Array.from({ length: n }, () => []);
  const up: number[][] = Array.from({ length: n }, () => []);
  const indeg = new Int32Array(n);
  edges.forEach((e, i) => {
    const a = idx.get(e.premise)!, b = idx.get(e.dependent)!;
    // undirected neighbours for ordering and components use every edge
    if (back[i]) return;
    down[a].push(b); up[b].push(a); indeg[b]++;
  });

  // 2. longest-path layers
  const layer = new Int32Array(n);
  const topo: number[] = [];
  {
    const deg = Int32Array.from(indeg);
    const q: number[] = [];
    for (let v = 0; v < n; v++) if (!deg[v]) q.push(v);
    for (let h = 0; h < q.length; h++) {
      const v = q[h];
      topo.push(v);
      for (const w of down[v]) {
        layer[w] = Math.max(layer[w], layer[v] + 1);
        if (--deg[w] === 0) q.push(w);
      }
    }
  }
  for (let t = topo.length - 1; t >= 0; t--) {
    const v = topo[t];
    if (up[v].length || !down[v].length) continue;
    let m = Infinity;
    for (const w of down[v]) m = Math.min(m, layer[w]);
    layer[v] = Math.max(layer[v], m - 1);
  }

  // weakly connected components (union-find over every edge)
  const parent = Int32Array.from({ length: n }, (_, i) => i);
  const find = (x: number): number => { while (parent[x] !== x) { parent[x] = parent[parent[x]]; x = parent[x]; } return x; };
  for (const e of edges) { const a = find(idx.get(e.premise)!), b = find(idx.get(e.dependent)!); if (a !== b) parent[Math.max(a, b)] = Math.min(a, b); }
  const groups = new Map<number, number[]>();
  for (let v = 0; v < n; v++) { const r = find(v); const g = groups.get(r); if (g) g.push(v); else groups.set(r, [v]); }
  const linked: number[][] = [], single: number[] = [];
  for (const g of groups.values()) (g.length > 1 ? linked.push(g) : single.push(g[0]));
  linked.sort((a, b) => a[0] - b[0]); // members are in document order already

  // undirected neighbours for the barycentre sweeps
  const nbUp: number[][] = up, nbDown: number[][] = down;
  const pos = new Float64Array(n);
  const sweeps = opt.sweeps ?? 6;
  const placed = new Map<string, PlacedNode>();
  const rows: string[][] = [];
  type Block = { w: number; h: number; place: (ox: number, oy: number) => void };
  const blocks: Block[] = [];
  const stepX = opt.nodeW + opt.gapX, stepY = opt.nodeH + opt.gapY;

  linked.forEach((members, ci) => {
    let top = Infinity, bottom = -Infinity;
    for (const v of members) { top = Math.min(top, layer[v]); bottom = Math.max(bottom, layer[v]); }
    const L: number[][] = Array.from({ length: bottom - top + 1 }, () => []);
    for (const v of members) L[layer[v] - top].push(v); // document order
    const setPos = () => L.forEach((row) => row.forEach((v, i) => { pos[v] = (i + 0.5) / row.length; }));
    setPos();
    const bary = (v: number, nb: number[][]) => {
      const list = nb[v];
      if (!list.length) return pos[v];
      let s = 0;
      for (const w of list) s += pos[w];
      return s / list.length;
    };
    for (let s = 0; s < sweeps; s++) {
      const goingDown = s % 2 === 0;
      const order = goingDown ? L.map((_, i) => i) : L.map((_, i) => L.length - 1 - i);
      for (const li of order) {
        const row = L[li];
        const nb = goingDown ? nbUp : nbDown;
        const b = new Map(row.map((v) => [v, bary(v, nb)]));
        row.sort((a, c) => b.get(a)! - b.get(c)! || a - c);
        row.forEach((v, i) => { pos[v] = (i + 0.5) / row.length; });
      }
    }
    // wrap wide layers into several rows of the same band
    const visual: { v: number[]; layer: number }[] = [];
    for (let li = 0; li < L.length; li++) {
      const row = L[li];
      if (!row.length) continue;
      for (let i = 0; i < row.length; i += opt.perRow) visual.push({ v: row.slice(i, i + opt.perRow), layer: li + top });
    }
    const widest = Math.max(...visual.map((r) => r.v.length));
    const w = widest * stepX - opt.gapX;
    const h = visual.length * stepY - opt.gapY;
    blocks.push({
      w, h,
      place: (ox, oy) => {
        visual.forEach((r, ri) => {
          const rw = r.v.length * stepX - opt.gapX;
          const x0 = ox + (w - rw) / 2;
          rows.push(r.v.map((v) => keys[v]));
          r.v.forEach((v, i) => {
            placed.set(keys[v], { key: keys[v], x: x0 + i * stepX, y: oy + ri * stepY, layer: r.layer, row: rows.length - 1, comp: ci, cycle: inCycle(v) });
          });
        });
      },
    });
  });

  if (single.length) {
    single.sort((a, b) => a - b);
    // a grid about as wide as the view is shaped
    const per = Math.max(1, Math.min(16, Math.round(Math.sqrt((single.length * (opt.aspect ?? 1.6) * stepY) / stepX))));
    const nRows = Math.ceil(single.length / per);
    const cols = Math.min(per, single.length);
    const ci = linked.length;
    blocks.push({
      w: cols * stepX - opt.gapX,
      h: nRows * stepY - opt.gapY,
      place: (ox, oy) => {
        for (let r = 0; r < nRows; r++) {
          const chunk = single.slice(r * per, (r + 1) * per);
          rows.push(chunk.map((v) => keys[v]));
          chunk.forEach((v, i) => placed.set(keys[v], { key: keys[v], x: ox + i * stepX, y: oy + r * stepY, layer: 0, row: rows.length - 1, comp: ci, cycle: false }));
        }
      },
    });
  }

  // 4. shelf packing
  const pad = 24, gapComp = 72;
  const area = blocks.reduce((a, b) => a + (b.w + gapComp) * (b.h + gapComp), 0);
  const shelfW = Math.max(opt.maxWidth, Math.sqrt(area * (opt.aspect ?? 1.6)), ...blocks.map((b) => b.w));
  let x = pad, y = pad, shelfH = 0, width = 0;
  for (const b of blocks) {
    if (x > pad && x + b.w > shelfW + pad) { x = pad; y += shelfH + gapComp; shelfH = 0; }
    b.place(x, y);
    x += b.w + gapComp;
    shelfH = Math.max(shelfH, b.h);
    width = Math.max(width, x - gapComp + pad);
  }
  const height = blocks.length ? y + shelfH + pad : 0;

  const placedEdges: PlacedEdge[] = edges.map((e, i) => {
    const a = idx.get(e.premise)!, b = idx.get(e.dependent)!;
    return { ...e, back: back[i], cycle: scc[a] === scc[b] && sccSize[scc[a]] > 1 };
  });
  return { nodes: placed, edges: placedEdges, width, height, rows };
}

/** Keys reachable from `start` along `next` (start included). */
export function closure(start: string, next: Map<string, string[]>): Set<string> {
  const seen = new Set([start]);
  const q = [start];
  for (let h = 0; h < q.length; h++) for (const w of next.get(q[h]) ?? []) if (!seen.has(w)) { seen.add(w); q.push(w); }
  return seen;
}
