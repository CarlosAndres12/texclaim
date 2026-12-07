import * as React from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ListChecks, Maximize, Minus, PenLine, Plus, RotateCw, Search, Workflow, X } from "lucide-react";
import type { ClaimLink, ClaimRow, Project, Verdict } from "@/lib/api";
import { cn, VERDICT_COLOR } from "@/lib/utils";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton, Tooltip } from "@/components/ui/misc";
import { Switch } from "@/components/ui/switch";
import { EmptyState, ErrorState, VerdictBadge, VerdictMark } from "@/components/common";
import { VerdictPicker } from "@/components/VerdictPicker";
import { DependencyPanel } from "@/components/DependencyPanel";
import { isNotFound, useReport } from "./hooks";
import { CheckLinks, Why } from "./Claims";
import { closure, DEFAULT_LAYOUT, layoutDeps, type Layout, type PlacedEdge } from "./depsLayout";

type Scope = "linked" | "all";
/** How a link is drawn: passes verdicts on, suggested, not confirmed by the checks, rejected by you */
type Shown = "active" | "suggested" | "not-confirmed" | "rejected";

const W = DEFAULT_LAYOUT.nodeW, H = DEFAULT_LAYOUT.nodeH;
const FLAGGED: Verdict[] = ["CONTRADICTED", "PARTIALLY_SUPPORTED", "NOT_FOUND"];
const MIN_K = 0.05, MAX_K = 2.5;

const shownOf = (l: ClaimLink): Shown =>
  l.status === "active" ? "active" : l.status === "suggested" ? "suggested" : l.origin === "human" ? "rejected" : "not-confirmed";

const DASH: Record<Shown, string | undefined> = { active: undefined, suggested: "6 4", "not-confirmed": "2 4", rejected: "1 5" };
const INK: Record<Shown, string> = { active: "var(--ink-2)", suggested: "var(--muted-foreground)", "not-confirmed": "var(--muted-foreground)", rejected: "var(--faint)" };

const isFlagged = (c: ClaimRow) => c.verdict_source === "cascade" || (!!c.effective_verdict && FLAGGED.includes(c.effective_verdict));

function nodeStyle(c: ClaimRow): React.CSSProperties {
  const v = c.effective_verdict;
  if (!v) return { background: "var(--card)", borderStyle: "dashed", borderColor: "var(--input)" };
  const color = VERDICT_COLOR[v];
  const tint = `color-mix(in oklab, ${color} 8%, var(--card))`;
  const line = `color-mix(in oklab, ${color} 22%, var(--card))`;
  return {
    borderColor: `color-mix(in oklab, ${color} 55%, transparent)`,
    background: c.verdict_source === "cascade" ? `repeating-linear-gradient(135deg, ${line} 0 1.5px, ${tint} 1.5px 6px)` : tint,
  };
}

/** One link as an SVG path: single line (based on), double (says the same in other words) or
 * triple (repeats word for word); dashed when it does not pass verdicts on. */
function EdgePath({ d, kind, shown, mode }: { d: string; kind: ClaimLink["kind"]; shown: Shown; mode: "chain" | "dim" | "normal" }) {
  const color = mode === "chain" ? "var(--foreground)" : INK[shown];
  const dash = DASH[shown];
  const w = mode === "chain" ? 1.9 : 1.3;
  const marker = `url(#dep-arrow-${mode === "chain" ? "hi" : shown === "active" ? "ink" : "muted"})`;
  const common = { d, fill: "none", strokeDasharray: dash, strokeLinecap: "butt" as const };
  return (
    <g opacity={mode === "dim" ? 0.12 : 1}>
      {kind === "repeats" ? (
        <>
          <path {...common} stroke={color} strokeWidth={w + 5} markerEnd={marker} />
          <path {...common} stroke="var(--card)" strokeWidth={w + 2.6} />
          <path {...common} stroke={color} strokeWidth={w * 0.8} />
        </>
      ) : kind === "restates" ? (
        <>
          <path {...common} stroke={color} strokeWidth={w + 2.8} markerEnd={marker} />
          <path {...common} stroke="var(--card)" strokeWidth={w + 0.4} />
        </>
      ) : (
        <path {...common} stroke={color} strokeWidth={w} markerEnd={marker} />
      )}
    </g>
  );
}

/** Where each link leaves its premise and enters its dependent: spread along the edge of the
 * box, in the order of the other end, so parallel links do not overlap. */
function ports(layout: Layout) {
  const outs = new Map<string, PlacedEdge[]>(), ins = new Map<string, PlacedEdge[]>();
  for (const e of layout.edges) {
    if (e.back) continue;
    (outs.get(e.premise) ?? outs.set(e.premise, []).get(e.premise)!).push(e);
    (ins.get(e.dependent) ?? ins.set(e.dependent, []).get(e.dependent)!).push(e);
  }
  const at = new Map<string, { x1: number; x2: number }>();
  const spread = (list: PlacedEdge[], other: (e: PlacedEdge) => string, set: (e: PlacedEdge, off: number) => void) => {
    list.sort((a, b) => layout.nodes.get(other(a))!.x - layout.nodes.get(other(b))!.x);
    const step = Math.min(16, (W * 0.7) / Math.max(1, list.length));
    list.forEach((e, i) => set(e, (i - (list.length - 1) / 2) * step));
  };
  for (const list of outs.values()) spread(list, (e) => e.dependent, (e, off) => { const p = at.get(e.id) ?? { x1: 0, x2: 0 }; p.x1 = off; at.set(e.id, p); });
  for (const list of ins.values()) spread(list, (e) => e.premise, (e, off) => { const p = at.get(e.id) ?? { x1: 0, x2: 0 }; p.x2 = off; at.set(e.id, p); });
  return at;
}

function edgeD(e: PlacedEdge, layout: Layout, off: { x1: number; x2: number } | undefined) {
  const p = layout.nodes.get(e.premise)!, q = layout.nodes.get(e.dependent)!;
  if (e.back) {
    // against the flow: round the right side of both boxes
    const x1 = p.x + W, y1 = p.y + H / 2, x2 = q.x + W, y2 = q.y + H / 2;
    const bulge = 46 + Math.min(120, Math.abs(y1 - y2) * 0.15);
    const bx = Math.max(x1, x2) + bulge;
    return `M${x1},${y1} C${bx},${y1} ${bx},${y2} ${x2 + 7},${y2}`;
  }
  const x1 = p.x + W / 2 + (off?.x1 ?? 0), y1 = p.y + H;
  const x2 = q.x + W / 2 + (off?.x2 ?? 0), y2 = q.y - 7;
  const c = Math.max(26, (y2 - y1) * 0.45);
  return `M${x1},${y1} C${x1},${y1 + c} ${x2},${y2 - c} ${x2},${y2}`;
}

function DepNode({ c, x, y, cycle, state, match, focusable, ups, downs, onSelect, label }: {
  c: ClaimRow; x: number; y: number; cycle: boolean; state: "selected" | "chain" | "dim" | "normal"; match: boolean; focusable: boolean;
  ups: number; downs: number; onSelect: (key: string) => void; label: string;
}) {
  const { t } = useTranslation();
  const v = c.effective_verdict;
  const how = v ? `${t(`verdict.${v}`)} (${t(`deps.source.${c.verdict_source ?? "model"}`)})` : t("deps.notChecked");
  const aria = t("deps.nodeLabel", { label, how, premises: ups, dependents: downs, text: c.text }) + (cycle ? `. ${t("deps.legend.cycle")}` : "");
  return (
    <button type="button" data-node data-testid="dep-node" data-key={c.key} data-verdict={v ?? ""} data-source={c.verdict_source ?? ""}
      data-state={state} data-match={match ? "1" : undefined} data-cycle={cycle ? "1" : undefined}
      tabIndex={focusable ? 0 : -1} aria-pressed={state === "selected"} aria-label={aria} title={c.text}
      onClick={() => onSelect(c.key)}
      className={cn(
        "absolute flex cursor-pointer flex-col gap-0.5 overflow-hidden rounded-md border px-2 py-1.5 text-left transition-[opacity,box-shadow] duration-150 outline-none",
        "focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-1 focus-visible:ring-offset-background",
        state === "selected" && "shadow-[0_0_0_2px_var(--foreground)]",
        state === "dim" && "opacity-25",
        match && state !== "selected" && "shadow-[0_0_0_3px_var(--marker)]",
      )}
      style={{ left: x, top: y, width: W, height: H, ...nodeStyle(c) }}>
      <span className="flex w-full items-center gap-1.5">
        {v ? <VerdictMark verdict={v} hatched={c.verdict_source === "cascade"} className="size-4 text-[11px]" /> : <span aria-hidden className="inline-block size-4 shrink-0 rounded-sm border border-dashed border-input" />}
        <span className="font-mono text-[11px] font-medium text-ink-2">{label}</span>
        {c.verdict_source === "human" && <PenLine aria-hidden className="size-3 text-ink-2" data-testid="dep-node-human" />}
        {cycle && <RotateCw aria-hidden className="size-3 text-pencil" />}
        <span className="ml-auto font-mono text-[10px] text-muted-foreground tabular-nums">↑{ups} ↓{downs}</span>
      </span>
      <span className="line-clamp-2 font-serif text-[12.5px] leading-[1.3] text-foreground group-data-[zoom=far]/canvas:hidden">{c.text}</span>
    </button>
  );
}

function LegendLine({ kind, shown }: { kind: ClaimLink["kind"]; shown: Shown }) {
  return (
    <svg width="34" height="12" aria-hidden className="shrink-0 overflow-visible">
      <EdgePath d="M1,6 L27,6" kind={kind} shown={shown} mode="normal" />
    </svg>
  );
}

function Legend() {
  const { t } = useTranslation();
  const item = "flex items-center gap-1.5 whitespace-nowrap";
  return (
    <div className="flex flex-wrap items-center gap-x-5 gap-y-1.5 border-t px-3 py-2 text-[11px] text-ink-2" data-testid="deps-legend">
      <span className={item}><LegendLine kind="derives" shown="active" />{t("deps.legend.active")}</span>
      <span className={item}><LegendLine kind="derives" shown="suggested" />{t("deps.legend.suggested")}</span>
      <span className={item}><LegendLine kind="derives" shown="not-confirmed" />{t("deps.legend.notConfirmed")}</span>
      <span className="h-3 w-px bg-border" aria-hidden />
      <span className={item}><LegendLine kind="derives" shown="active" />{t("deps.legend.derives")}</span>
      <span className={item}><LegendLine kind="restates" shown="active" />{t("deps.legend.restates")}</span>
      <span className={item}><LegendLine kind="repeats" shown="active" />{t("deps.legend.repeats")}</span>
      <span className="h-3 w-px bg-border" aria-hidden />
      <span className={item}><VerdictMark verdict="CONTRADICTED" hatched className="size-3.5 text-[10px]" />{t("deps.legend.inherited")}</span>
      <span className={item}><PenLine className="size-3" />{t("deps.legend.human")}</span>
      <span className={item}><RotateCw className="size-3 text-pencil" />{t("deps.legend.cycle")}</span>
    </div>
  );
}

function ClaimPane({ c, project, labels, byKey, ups, downs, onClose }: {
  c: ClaimRow; project: Project; labels: Record<string, string>; byKey: Record<string, ClaimRow>; ups: number; downs: number; onClose: () => void;
}) {
  const { t } = useTranslation();
  return (
    <Card className="space-y-3 p-4" data-testid="deps-pane" data-key={c.key}>
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1 space-y-1">
          <p className="flex flex-wrap items-center gap-x-2 font-mono text-[11px] text-muted-foreground">
            <span className="font-medium text-ink-2">{labels[c.key]}</span><span>{c.file}:{c.line}</span>
            {c.section && <span className="font-sans">{c.section}</span>}
          </p>
          <p className="font-serif text-[15px] leading-snug">{c.text}</p>
        </div>
        <Button variant="ghost" size="icon-sm" onClick={onClose} aria-label={t("app.close")} data-testid="deps-pane-close"><X /></Button>
      </div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
        {c.effective_verdict ? <VerdictBadge verdict={c.effective_verdict} /> : <span className="text-muted-foreground">{t("deps.notChecked")}</span>}
        {c.verdict_source && <span className="text-ink-2" data-testid="deps-pane-source">{t(`deps.source.${c.verdict_source}`)}</span>}
        <span className="ml-auto text-muted-foreground tabular-nums" data-testid="deps-pane-chain">{t("deps.chainCount", { up: ups, down: downs })}</span>
      </div>
      <Why c={c} labels={labels} byKey={byKey} />
      <VerdictPicker pid={project.id} claimKey={c.key} current={c.human} />
      <DependencyPanel pid={project.id} claimKey={c.key} className="border-t pt-3" />
      <Button variant="link" size="sm" className="h-auto p-0 text-xs" asChild>
        <Link to={`/projects/${project.id}/claims?c=${encodeURIComponent(c.key)}`}>{t("deps.openInClaims")}</Link>
      </Button>
    </Card>
  );
}

export default function DependenciesTab({ project }: { project: Project }) {
  const { t } = useTranslation();
  const [params, setParams] = useSearchParams();
  const { data: report, isLoading, error, refetch } = useReport(project.id, !!project.summary);
  const [scope, setScope] = React.useState<Scope>("linked");
  const [flaggedOnly, setFlaggedOnly] = React.useState(false);
  const [showRejected, setShowRejected] = React.useState(false);
  const [crossOnly, setCrossOnly] = React.useState(params.get("cross") === "1");
  const [query, setQuery] = React.useState("");
  const selected = params.get("c");
  const select = React.useCallback((key: string | null) => setParams((p) => {
    if (key) p.set("c", key); else p.delete("c");
    return p;
  }, { replace: true }), [setParams]);

  const claims = React.useMemo(() => report?.claims ?? [], [report]);
  const links = React.useMemo(() => report?.links ?? [], [report]);
  const byKey = React.useMemo(() => Object.fromEntries(claims.map((c) => [c.key, c])), [claims]);
  const labels = React.useMemo(() => Object.fromEntries(claims.map((c) => [c.key, c.label ?? `L${c.line}`])), [claims]);
  const rejectedCount = React.useMemo(() => links.filter((l) => shownOf(l) === "rejected").length, [links]);
  const crossCount = React.useMemo(() => links.filter((l) => l.cross_document && shownOf(l) !== "rejected").length, [links]);

  // the links drawn, and the claims shown
  const { keys, drawn, premisesOf, dependentsOf } = React.useMemo(() => {
    const drawn = links.filter((l) => l.dependent !== l.premise && byKey[l.dependent] && byKey[l.premise] && (showRejected || shownOf(l) !== "rejected")
      && (!crossOnly || !!l.cross_document));
    // chains follow the links that are not rejected by you
    const premisesOf = new Map<string, string[]>(), dependentsOf = new Map<string, string[]>();
    for (const l of drawn) {
      if (shownOf(l) === "rejected") continue;
      (premisesOf.get(l.dependent) ?? premisesOf.set(l.dependent, []).get(l.dependent)!).push(l.premise);
      (dependentsOf.get(l.premise) ?? dependentsOf.set(l.premise, []).get(l.premise)!).push(l.dependent);
    }
    let shown = new Set<string>();
    if (scope === "all") claims.forEach((c) => shown.add(c.key));
    else drawn.forEach((l) => { shown.add(l.premise); shown.add(l.dependent); });
    if (flaggedOnly) {
      const keep = new Set<string>();
      for (const c of claims) {
        if (!shown.has(c.key) || !isFlagged(c) || keep.has(c.key)) continue;
        closure(c.key, premisesOf).forEach((k) => keep.add(k));
        closure(c.key, dependentsOf).forEach((k) => keep.add(k));
      }
      shown = new Set([...shown].filter((k) => keep.has(k)));
    }
    const keys = claims.filter((c) => shown.has(c.key)).map((c) => c.key); // document order
    return { keys, drawn: drawn.filter((l) => shown.has(l.premise) && shown.has(l.dependent)), premisesOf, dependentsOf };
  }, [claims, links, byKey, scope, flaggedOnly, showRejected, crossOnly]);

  const hasNodes = keys.length > 0; // the canvas exists
  // packed to the shape of the view (rounded, so a small resize does not lay it out again)
  const [aspect, setAspect] = React.useState(1.6);
  const layout = React.useMemo(() => layoutDeps(keys, drawn.map((l) => ({ id: l.id, premise: l.premise, dependent: l.dependent })), { ...DEFAULT_LAYOUT, aspect }), [keys, drawn, aspect]);
  const linkById = React.useMemo(() => new Map(drawn.map((l) => [l.id, l])), [drawn]);
  const portAt = React.useMemo(() => ports(layout), [layout]);

  // the chain of the selected claim: everything it rests on, and everything resting on it
  const sel = selected && layout.nodes.has(selected) ? selected : null;
  const chain = React.useMemo(() => {
    if (!sel) return null;
    const up = closure(sel, premisesOf), down = closure(sel, dependentsOf);
    return { up, down, all: new Set([...up, ...down]) };
  }, [sel, premisesOf, dependentsOf]);

  const q = query.trim().toLowerCase();
  const matches = React.useMemo(() => (q ? keys.filter((k) => `${byKey[k].text} ${labels[k]} ${byKey[k].file}:${byKey[k].line}`.toLowerCase().includes(q)) : []), [q, keys, byKey, labels]);
  const matchSet = React.useMemo(() => new Set(matches), [matches]);

  // pan and zoom: applied straight to the DOM so 300+ nodes are not re-rendered on every move
  const viewport = React.useRef<HTMLDivElement>(null);
  const canvas = React.useRef<HTMLDivElement>(null);
  const view = React.useRef({ x: 0, y: 0, k: 1 });
  const apply = React.useCallback(() => {
    const el = canvas.current;
    if (!el) return;
    const { x, y, k } = view.current;
    el.style.transform = `translate(${x}px, ${y}px) scale(${k})`;
    el.dataset.zoom = k < 0.5 ? "far" : "near";
  }, []);
  const fit = React.useCallback(() => {
    const vp = viewport.current;
    if (!vp || !layout.width) return;
    const k = Math.max(MIN_K, Math.min(1, (vp.clientWidth - 16) / layout.width, (vp.clientHeight - 16) / layout.height));
    view.current = { k, x: (vp.clientWidth - layout.width * k) / 2, y: Math.max(8, (vp.clientHeight - layout.height * k) / 2) };
    apply();
  }, [layout, apply]);
  const zoomBy = React.useCallback((f: number, cx?: number, cy?: number) => {
    const vp = viewport.current;
    if (!vp) return;
    const v = view.current;
    const k = Math.max(MIN_K, Math.min(MAX_K, v.k * f));
    const px = cx ?? vp.clientWidth / 2, py = cy ?? vp.clientHeight / 2;
    view.current = { k, x: px - ((px - v.x) * k) / v.k, y: py - ((py - v.y) * k) / v.k };
    apply();
  }, [apply]);
  const reveal = React.useCallback((key: string) => {
    const vp = viewport.current, n = layout.nodes.get(key);
    if (!vp || !n) return;
    const v = view.current;
    const sx = n.x * v.k + v.x, sy = n.y * v.k + v.y;
    if (sx >= 0 && sy >= 0 && sx + W * v.k <= vp.clientWidth && sy + H * v.k <= vp.clientHeight) return;
    const k = Math.max(v.k, 0.6);
    view.current = { k, x: vp.clientWidth / 2 - (n.x + W / 2) * k, y: vp.clientHeight / 2 - (n.y + H / 2) * k };
    apply();
  }, [layout, apply]);

  // fit when the filters change (not when a link edit refreshes the report)
  const fitKey = `${scope}|${flaggedOnly}|${showRejected}|${hasNodes}|${aspect}`;
  const fitted = React.useRef("");
  React.useLayoutEffect(() => {
    if (!layout.width || fitted.current === fitKey) return;
    fitted.current = fitKey;
    fit();
    if (sel) reveal(sel);
  }, [fitKey, layout, fit, reveal, sel]);

  React.useEffect(() => {
    const vp = viewport.current;
    if (!vp) return;
    const measure = () => { if (vp.clientHeight) setAspect(Math.min(4, Math.max(0.5, Math.round((vp.clientWidth / vp.clientHeight) * 4) / 4))); };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(vp);
    return () => ro.disconnect();
  }, [hasNodes]);

  React.useEffect(() => {
    const vp = viewport.current;
    if (!vp) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const r = vp.getBoundingClientRect();
      zoomBy(Math.exp(-e.deltaY * (e.deltaMode === 1 ? 0.05 : 0.0018)), e.clientX - r.left, e.clientY - r.top);
    };
    vp.addEventListener("wheel", onWheel, { passive: false });
    return () => vp.removeEventListener("wheel", onWheel);
  }, [zoomBy, hasNodes]);

  const drag = React.useRef<{ x: number; y: number; vx: number; vy: number; moved: boolean } | null>(null);
  const onPointerDown = (e: React.PointerEvent) => {
    if ((e.target as HTMLElement).closest("[data-node]") || e.button !== 0) return;
    drag.current = { x: e.clientX, y: e.clientY, vx: view.current.x, vy: view.current.y, moved: false };
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
  };
  const onPointerMove = (e: React.PointerEvent) => {
    const d = drag.current;
    if (!d) return;
    const dx = e.clientX - d.x, dy = e.clientY - d.y;
    if (Math.abs(dx) + Math.abs(dy) > 3) d.moved = true;
    view.current = { ...view.current, x: d.vx + dx, y: d.vy + dy };
    apply();
  };
  const onPointerUp = () => {
    if (drag.current && !drag.current.moved) select(null);
    drag.current = null;
  };

  // keyboard: arrows move between linked claims (up: what it rests on; down: what rests on it;
  // left/right: the row), Enter or Space selects, Escape clears
  const focusKey = (key: string) => {
    select(key);
    reveal(key);
    requestAnimationFrame(() => canvas.current?.querySelector<HTMLElement>(`[data-key="${CSS.escape(key)}"]`)?.focus());
  };
  const onKeyDown = (e: React.KeyboardEvent) => {
    const el = (e.target as HTMLElement).closest<HTMLElement>("[data-node]");
    if (e.key === "Escape") { select(null); return; }
    if (e.key === "+" || e.key === "=") { zoomBy(1.2); return; }
    if (e.key === "-") { zoomBy(1 / 1.2); return; }
    if (!el) return;
    const key = el.dataset.key!, n = layout.nodes.get(key)!;
    const nearest = (list: string[]) => list.filter((k) => layout.nodes.has(k))
      .sort((a, b) => Math.abs(layout.nodes.get(a)!.x - n.x) - Math.abs(layout.nodes.get(b)!.x - n.x))[0];
    let next: string | undefined;
    if (e.key === "ArrowUp") next = nearest(premisesOf.get(key) ?? []) ?? nearest(layout.rows[n.row - 1]?.filter((k) => layout.nodes.get(k)!.comp === n.comp) ?? []);
    else if (e.key === "ArrowDown") next = nearest(dependentsOf.get(key) ?? []) ?? nearest(layout.rows[n.row + 1]?.filter((k) => layout.nodes.get(k)!.comp === n.comp) ?? []);
    else if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      const row = layout.rows[n.row], i = row.indexOf(key);
      next = row[i + (e.key === "ArrowLeft" ? -1 : 1)];
    } else if (e.key === "Home") next = keys[0];
    else return;
    e.preventDefault();
    if (next) focusKey(next);
  };
  const searchNext = () => {
    if (!matches.length) return;
    const i = sel ? matches.indexOf(sel) : -1;
    focusKey(matches[(i + 1) % matches.length]);
  };

  if (isLoading) return <Skeleton className="h-[640px]" />;
  if (isNotFound(error) || !report) return error && !isNotFound(error) ? <ErrorState error={error} onRetry={() => refetch()} /> : <EmptyState icon={<Workflow />} title={t("project.notChecked")} body={t("project.startFirst")} />;
  if (!links.length) {
    return (
      <div data-testid="deps-empty">
        <EmptyState icon={<Workflow />} title={t("deps.emptyTitle")} className="bg-card"
          body={<>{t("deps.emptyBody")}<span className="mt-2 block text-xs text-muted-foreground">{t("deps.emptyHint")}</span></>}
          action={<Button variant="outline" size="sm" asChild><Link to={`/projects/${project.id}/claims`}><ListChecks />{t("deps.openClaims")}</Link></Button>} />
      </div>
    );
  }

  const counts = { active: 0, suggested: 0, "not-confirmed": 0, rejected: 0 } as Record<Shown, number>;
  for (const l of drawn) counts[shownOf(l)]++;
  const cycles = [...layout.nodes.values()].filter((n) => n.cycle).length;
  const selClaim = sel ? byKey[sel] : null;
  const dimSearch = !chain && matches.length > 0;
  const tabStop = sel ?? keys[0];
  // chain edges on top
  const order = [...layout.edges].sort((a, b) => Number(!!chain && chain.all.has(a.premise) && chain.all.has(a.dependent)) - Number(!!chain && chain.all.has(b.premise) && chain.all.has(b.dependent)));

  return (
    <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_420px]">
      <Card className="relative min-w-0 overflow-hidden">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b p-3">
          <div className="inline-flex rounded-md border bg-well p-0.5" role="radiogroup" aria-label={t("deps.scopeLabel")}>
            {(["linked", "all"] as Scope[]).map((s) => (
              <button key={s} role="radio" aria-checked={scope === s} onClick={() => setScope(s)} data-testid={`deps-scope-${s}`}
                className={cn("cursor-pointer rounded-[4px] px-2.5 py-0.5 text-[13px] transition-colors", scope === s ? "bg-card font-semibold shadow-[inset_0_0_0_1px_var(--input)]" : "text-muted-foreground hover:text-foreground")}>
                {t(`deps.scope.${s}`)}
              </button>
            ))}
          </div>
          <Label className="text-xs font-normal" title={t("deps.flaggedHint")}><Switch checked={flaggedOnly} onCheckedChange={setFlaggedOnly} data-testid="deps-flagged" />{t("deps.flagged")}</Label>
          {(crossOnly || crossCount > 0) && (
            <Label className="text-xs font-normal"><Switch checked={crossOnly} onCheckedChange={setCrossOnly} data-testid="deps-cross" />{t("multi.crossOnly")} <span className="text-muted-foreground tabular-nums">{crossCount}</span></Label>
          )}
          {rejectedCount > 0 && (
            <Label className="text-xs font-normal"><Switch checked={showRejected} onCheckedChange={setShowRejected} data-testid="deps-rejected" />{t("deps.showRejected")} <span className="text-muted-foreground tabular-nums">{rejectedCount}</span></Label>
          )}
          <div className="relative w-full sm:w-60">
            <Search className="absolute top-2.5 left-3 size-4 text-muted-foreground" />
            <Input className="pl-9" placeholder={t("deps.search")} value={query} onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); searchNext(); } }}
              aria-label={t("deps.search")} aria-describedby="deps-search-count" data-testid="deps-search" />
          </div>
          {q && <span id="deps-search-count" className="text-xs text-muted-foreground tabular-nums" aria-live="polite">{t("deps.matches", { count: matches.length })}</span>}
          <div className="ml-auto"><CheckLinks project={project} /></div>
        </div>
        <div className="flex flex-wrap gap-x-4 gap-y-1 border-b px-3 py-1.5 text-[11px] text-muted-foreground tabular-nums" data-testid="deps-stats">
          <span>{t("deps.stats", { claims: keys.length, links: drawn.length })}</span>
          <span>{t("deps.counts", { active: counts.active, suggested: counts.suggested, notConfirmed: counts["not-confirmed"] })}</span>
          {cycles > 0 && <span className="text-pencil" data-testid="deps-cycles">{t("deps.cycles", { count: cycles })}</span>}
          {crossCount > 0 && <span data-testid="deps-cross-count">{t("multi.crossLinks", { count: drawn.filter((l) => l.cross_document).length })}</span>}
        </div>
        {keys.length === 0 ? (
          <EmptyState title={t("deps.noMatch")} className="m-4 border-input" />
        ) : (
          <div className="relative">
            <div ref={viewport} className="relative h-[calc(100vh-330px)] min-h-[520px] w-full cursor-grab touch-none overflow-hidden bg-[radial-gradient(circle_at_1px_1px,var(--border)_1px,transparent_0)] [background-size:22px_22px] active:cursor-grabbing"
              onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={onPointerUp} onPointerCancel={() => { drag.current = null; }}
              data-testid="deps-canvas">
              <div ref={canvas} className="group/canvas absolute top-0 left-0 origin-top-left" style={{ width: layout.width, height: layout.height }}
                role="group" aria-label={t("deps.graphLabel")} aria-roledescription={t("deps.roleGraph")} onKeyDown={onKeyDown}>
                <svg width={layout.width} height={layout.height} className="pointer-events-none absolute inset-0 overflow-visible" aria-hidden>
                  <defs>
                    {([["ink", "var(--ink-2)"], ["muted", "var(--muted-foreground)"], ["hi", "var(--foreground)"]] as const).map(([id, fill]) => (
                      <marker key={id} id={`dep-arrow-${id}`} viewBox="0 0 10 10" refX="1" refY="5" markerWidth="8" markerHeight="8" markerUnits="userSpaceOnUse" orient="auto">
                        <path d="M0,0 L10,5 L0,10 z" style={{ fill }} />
                      </marker>
                    ))}
                  </defs>
                  {order.map((e) => {
                    const l = linkById.get(e.id)!;
                    const inChain = !!chain && chain.all.has(e.premise) && chain.all.has(e.dependent) && shownOf(l) !== "rejected"
                      && ((chain.up.has(e.premise) && chain.up.has(e.dependent)) || (chain.down.has(e.premise) && chain.down.has(e.dependent)));
                    const mode = chain ? (inChain ? "chain" : "dim") : dimSearch && !(matchSet.has(e.premise) || matchSet.has(e.dependent)) ? "dim" : "normal";
                    return (
                      <g key={e.id} data-testid="dep-edge" data-id={e.id} data-premise={e.premise} data-dependent={e.dependent} data-kind={l.kind} data-cross={l.cross_document ? "1" : undefined}
                        data-shown={shownOf(l)} data-chain={inChain ? "1" : undefined} data-back={e.back ? "1" : undefined} data-cycle={e.cycle ? "1" : undefined}>
                        <EdgePath d={edgeD(e, layout, portAt.get(e.id))} kind={l.kind} shown={shownOf(l)} mode={mode} />
                      </g>
                    );
                  })}
                </svg>
                {keys.map((k) => {
                  const n = layout.nodes.get(k)!;
                  const state = sel === k ? "selected" : chain ? (chain.all.has(k) ? "chain" : "dim") : dimSearch && !matchSet.has(k) ? "dim" : "normal";
                  return (
                    <DepNode key={k} c={byKey[k]} x={n.x} y={n.y} cycle={n.cycle} state={state} match={matchSet.has(k)} focusable={k === tabStop}
                      ups={premisesOf.get(k)?.length ?? 0} downs={dependentsOf.get(k)?.length ?? 0} label={labels[k]}
                      onSelect={(key) => select(sel === key ? null : key)} />
                  );
                })}
              </div>
            </div>
            <div className="absolute right-3 bottom-3 flex flex-col gap-1 rounded-md border bg-card p-1">
              <Tooltip side="left" content={t("graph.zoomIn")}><Button variant="ghost" size="icon-sm" aria-label={t("graph.zoomIn")} onClick={() => zoomBy(1.25)}><Plus /></Button></Tooltip>
              <Tooltip side="left" content={t("graph.zoomOut")}><Button variant="ghost" size="icon-sm" aria-label={t("graph.zoomOut")} onClick={() => zoomBy(0.8)}><Minus /></Button></Tooltip>
              <Tooltip side="left" content={t("deps.fit")}><Button variant="ghost" size="icon-sm" aria-label={t("deps.fit")} onClick={fit} data-testid="deps-fit"><Maximize /></Button></Tooltip>
            </div>
          </div>
        )}
        <Legend />
        <p className="sr-only" aria-live="polite">{selClaim && chain ? t("deps.announce", { label: labels[selClaim.key], up: chain.up.size - 1, down: chain.down.size - 1 }) : ""}</p>
      </Card>

      <div className="min-w-0 xl:sticky xl:top-4 xl:max-h-[calc(100vh-2rem)] xl:self-start xl:overflow-auto xl:scrollbar-thin">
        {selClaim && chain ? (
          <ClaimPane c={selClaim} project={project} labels={labels} byKey={byKey} ups={chain.up.size - 1} downs={chain.down.size - 1} onClose={() => select(null)} />
        ) : (
          <Card className="space-y-3 p-4 text-sm" data-testid="deps-pane-empty">
            <p className="text-ink-2">{t("deps.selectHint")}</p>
            <p className="text-xs text-muted-foreground">{t("deps.keysHint")}</p>
            <p className="text-xs text-muted-foreground">{t("links.hint")}</p>
          </Card>
        )}
      </div>
    </div>
  );
}
