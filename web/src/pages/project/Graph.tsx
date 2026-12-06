import * as React from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import Graph from "graphology";
import forceAtlas2 from "graphology-layout-forceatlas2";
import { circular } from "graphology-layout";
import Sigma from "sigma";
import {
  Download, Image as ImageIcon, Maximize, Minus, Network, Plus, RefreshCw, Search, Terminal, X,
} from "lucide-react";
import { api, type ClaimLink, type GraphData, type GraphEdge, type GraphNode, type Project, type Verdict } from "@/lib/api";
import { cleanClaim, cn, VERDICT_HEX } from "@/lib/utils";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import { Skeleton, Tooltip } from "@/components/ui/misc";
import { Switch } from "@/components/ui/switch";
import { EmptyState, ErrorState, VerdictBadge } from "@/components/common";
import { useReport } from "./hooks";
import { FORCED, labelRenderer } from "./graphLabels";

type Kind = GraphNode["kind"];
type ColorMode = "verdict" | "kind" | "community";
type LayoutMode = "force" | "circular" | "section";

// Label priority by kind; within a kind, larger (better connected) nodes win
const KIND_PRIORITY: Record<Kind, number> = { document: 5, section: 4, work: 3, figure: 3, claim: 2, entity: 1 };

const KIND_HEX: Record<Kind, string> = {
  document: "#a39a8a",
  section: "#6e6556",
  claim: "#8a8371",
  work: "#3d6a8a",
  entity: "#a3660f",
  figure: "#2f6b62",
};
// Entity colours avoid the verdict hues (green, amber, red, purple, slate)
const ETYPE_HEX: Record<string, string> = {
  method: "#3d6a8a", dataset: "#2f6b62", metric: "#8a6a1f", task: "#4f5f87", result: "#9a3b5a", concept: "#77705f",
};
const ENTITY_IN_VERDICT_MODE = "#7f95a3";
// Dependency links between claims: violet ink, faded when only suggested
const DEP_HEX = "#5b4f91";

/** Dependency links of the report as graph edges (claim nodes carry their key). */
function dependencyEdges(data: GraphData | undefined, links: ClaimLink[] | undefined): (GraphEdge & { status: string })[] {
  if (!data || !links) return [];
  const byKey = new Map(data.nodes.filter((n) => n.kind === "claim" && n.key).map((n) => [n.key!, n.id]));
  return links.flatMap((l) => {
    const s = byKey.get(l.dependent), d = byKey.get(l.premise);
    return l.status === "rejected" || !s || !d ? [] : [{ id: `dep:${l.id}`, source: s, target: d, kind: `dep_${l.kind}`, status: l.status }];
  });
}
const COMMUNITY = ["#3d6a8a", "#a3660f", "#2f6b45", "#9a3b5a", "#5b4f91", "#2f6b62", "#8a6a1f", "#b3261e", "#4f5f87", "#6b5d45"];

function nodeColor(n: GraphNode, mode: ColorMode): string {
  if (mode === "community") return COMMUNITY[n.community % COMMUNITY.length];
  if (mode === "kind") return n.kind === "entity" ? ETYPE_HEX[n.etype || "concept"] ?? KIND_HEX.entity : KIND_HEX[n.kind];
  if (n.kind === "claim") return n.verdict ? VERDICT_HEX[n.verdict] : VERDICT_HEX.PENDING;
  if (n.kind === "work") {
    return n.status === "FULL_TEXT" ? KIND_HEX.work : n.status === "ABSTRACT_ONLY" ? "#8fb0c6" : "#c9c1ad";
  }
  if (n.kind === "entity") return ENTITY_IN_VERDICT_MODE;
  if (n.kind === "figure") return n.status === "FIGURE_NOT_RENDERED" ? "#c9c1ad" : KIND_HEX.figure;
  return KIND_HEX[n.kind];
}

function shorten(text: string, max: number) {
  if (text.length <= max) return text;
  const cut = text.slice(0, max);
  return cut.slice(0, Math.max(cut.lastIndexOf(" "), max - 8)).replace(/[\s,.:;-]+$/, "") + "…";
}

function buildGraph(data: GraphData, kinds: Set<Kind>, mode: ColorMode, layout: LayoutMode, dark: boolean, deps: (GraphEdge & { status: string })[] = []): Graph {
  const g = new Graph({ multi: true, type: "directed" });
  const sections = data.stats.sections;
  const maxDeg = Math.max(1, ...data.nodes.map((n) => n.degree));
  for (const n of data.nodes) {
    if (!kinds.has(n.kind)) continue;
    const base = n.kind === "document" ? 16 : n.kind === "section" ? 11 : n.kind === "work" || n.kind === "figure" ? 8 : n.kind === "claim" ? 6 : 5;
    const text = n.kind === "claim" ? cleanClaim(n.label) : n.label;
    g.addNode(n.id, {
      // Short labels on the canvas; the hovered node shows a longer one, the side panel the full text
      label: shorten(text, n.kind === "claim" ? 42 : n.kind === "work" ? 34 : 40),
      hoverLabel: shorten(text, 110),
      fullLabel: n.label,
      size: base + 8 * Math.sqrt(n.degree / maxDeg),
      color: nodeColor(n, mode),
      x: Math.random(), y: Math.random(),
      kind: n.kind,
      // Every label is a candidate; graphLabels.ts decides which fit without overlapping
      forceLabel: true,
    });
  }
  for (const e of data.edges) {
    if (!g.hasNode(e.source) || !g.hasNode(e.target)) continue;
    const color = e.verdict && e.verdict in VERDICT_HEX ? VERDICT_HEX[e.verdict as Verdict] + "cc" : dark ? "#8d877570" : "#4a463c70";
    g.addDirectedEdgeWithKey(e.id, e.source, e.target, {
      size: e.kind === "cites" || e.kind === "evidence" ? 1.6 : 0.8,
      color, kind: e.kind, type: "arrow",
    });
  }
  for (const e of deps) {
    if (!g.hasNode(e.source) || !g.hasNode(e.target)) continue;
    g.addDirectedEdgeWithKey(e.id, e.source, e.target, {
      size: e.status === "active" ? 2.2 : 1.2,
      color: DEP_HEX + (e.status === "active" ? "e6" : "59"), kind: e.kind, type: "arrow",
    });
  }
  if (layout === "circular") {
    circular.assign(g, { scale: 100 });
  } else if (layout === "section") {
    // Columns by section; claims under their section, works/entities to the right
    const col = new Map<string, number>(sections.map((s, i) => [`sec:${s}`, i]));
    const counts = new Map<number, number>();
    let entityIdx = 0;
    g.forEachNode((id, a) => {
      let c = a.kind === "document" ? -1 : a.kind === "section" ? col.get(id) ?? 0 : -2;
      if (a.kind === "claim") g.forEachInNeighbor(id, (nb) => { if (col.has(nb)) c = col.get(nb)!; });
      if (c === -2) c = sections.length + (a.kind === "work" ? 0 : 1 + (entityIdx++ % 3));
      const k = counts.get(c) ?? 0;
      counts.set(c, k + 1);
      g.mergeNodeAttributes(id, { x: c * 200, y: a.kind === "section" ? 0 : -(k + 1) * 70 });
    });
  } else {
    circular.assign(g, { scale: 100 });
    if (g.order > 1) {
      const settings = forceAtlas2.inferSettings(g);
      const barnesHut = g.order > 400;
      // adjustSizes keeps node discs apart, leaving room for labels (unstable with Barnes-Hut)
      forceAtlas2.assign(g, { iterations: g.order > 800 ? 120 : 300, settings: { ...settings, gravity: 1.2, scalingRatio: 8, barnesHutOptimize: barnesHut, adjustSizes: !barnesHut } });
    }
  }
  return g;
}

export default function GraphTab({ project }: { project: Project }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const { data, isLoading, error, refetch, isFetching } = useQuery({ queryKey: ["graph", project.id], queryFn: () => api.graph(project.id), retry: false, enabled: !!project.summary });
  const { data: report } = useReport(project.id, !!project.summary);
  const container = React.useRef<HTMLDivElement>(null);
  const sigmaRef = React.useRef<Sigma | null>(null);
  const overlays = React.useRef<(HTMLDivElement | null)[]>([]);
  const [kinds, setKinds] = React.useState<Set<Kind>>(new Set(["document", "section", "claim", "work", "entity", "figure"]));
  const [mode, setMode] = React.useState<ColorMode>("verdict");
  const [layout, setLayout] = React.useState<LayoutMode>("force");
  const [labels, setLabels] = React.useState(true);
  const [showDeps, setShowDeps] = React.useState(true);
  const depEdges = React.useMemo(() => dependencyEdges(data, report?.links), [data, report?.links]);
  const [selected, setSelected] = React.useState<string | null>(null);
  const [hovered, setHovered] = React.useState<string | null>(null);
  const [query, setQuery] = React.useState("");
  const graphRef = React.useRef<Graph | null>(null);
  const stateRef = React.useRef({ selected, hovered, query });
  stateRef.current = { selected, hovered, query };

  const nodesById = React.useMemo(() => new Map((data?.nodes ?? []).map((n) => [n.id, n])), [data]);

  React.useEffect(() => {
    if (!data || !container.current) return;
    const dark = document.documentElement.classList.contains("dark");
    const g = buildGraph(data, kinds, mode, layout, dark, showDeps ? depEdges : []);
    graphRef.current = g;
    const labelDraw = labelRenderer((node, d) => {
      const { selected: sel, hovered: hov } = stateRef.current;
      if (node === hov || node === sel) return FORCED;
      const focus = hov || sel;
      const kind = g.getNodeAttribute(node, "kind") as Kind;
      return (focus && g.areNeighbors(node, focus) ? 100 : 0) + KIND_PRIORITY[kind] * 10 + Math.min(d.size, 29) / 3;
    }, { text: dark ? "#ebe5d5" : "#1d1b16", halo: dark ? "#1c1a15d9" : "#fffdf8d9", card: dark ? "#1c1a15" : "#fffdf8" }, () => {
      // Keep labels out from under the legend and the zoom buttons
      const origin = container.current?.getBoundingClientRect();
      if (!origin) return [];
      return overlays.current.flatMap((el) => {
        if (!el) return [];
        const r = el.getBoundingClientRect();
        return [{ x0: r.left - origin.left - 4, y0: r.top - origin.top - 4, x1: r.right - origin.left + 4, y1: r.bottom - origin.top + 4 }];
      });
    }, KIND_PRIORITY.work * 10); // works, sections and the document may also be labelled above/below
    const sigma = new Sigma(g, container.current, {
      renderLabels: labels,
      defaultDrawNodeLabel: labelDraw.drawLabel,
      defaultDrawNodeHover: labelDraw.drawHover,
      stagePadding: window.innerWidth < 640 ? 70 : 40,
      labelColor: { color: dark ? "#ebe5d5" : "#1d1b16" },
      labelFont: "IBM Plex Sans Variable, ui-sans-serif, system-ui, sans-serif",
      labelSize: 12,
      defaultEdgeType: "arrow",
      zIndex: true,
      minCameraRatio: 0.05,
      maxCameraRatio: 8,
      nodeReducer: (node, attrs) => {
        const { selected: sel, hovered: hov, query: q } = stateRef.current;
        const focus = hov || sel;
        const res: Record<string, unknown> = { ...attrs };
        if (q && !String(attrs.fullLabel ?? attrs.label).toLowerCase().includes(q.toLowerCase())) {
          res.color = dark ? "#2a2720" : "#e6dfcf";
          res.label = "";
        }
        if (focus && node !== focus && !g.areNeighbors(node, focus)) {
          res.color = dark ? "#24221b" : "#ece6d8";
          res.label = "";
          res.zIndex = 0;
        } else if (focus) {
          res.zIndex = 1;
        }
        if (node === hov) res.label = attrs.hoverLabel;
        if (node === sel) { res.highlighted = true; res.size = (attrs.size as number) * 1.3; }
        return res;
      },
      edgeReducer: (edge, attrs) => {
        const { selected: sel, hovered: hov } = stateRef.current;
        const focus = hov || sel;
        if (focus && !g.extremities(edge).includes(focus)) return { ...attrs, hidden: true };
        return attrs;
      },
    });
    sigma.on("clickNode", ({ node }) => setSelected(node));
    sigma.on("clickStage", () => setSelected(null));
    sigma.on("enterNode", ({ node }) => { setHovered(node); container.current!.style.cursor = "pointer"; });
    sigma.on("leaveNode", () => { setHovered(null); container.current!.style.cursor = "default"; });
    labelDraw.attach(sigma);
    sigmaRef.current = sigma;
    return () => { sigma.kill(); sigmaRef.current = null; };
  }, [data, kinds, mode, layout, labels, showDeps, depEdges]);

  React.useEffect(() => { sigmaRef.current?.refresh(); }, [selected, hovered, query]);

  const focusNode = (id: string) => {
    setSelected(id);
    const s = sigmaRef.current, g = graphRef.current;
    if (!s || !g?.hasNode(id)) return;
    const pos = s.getNodeDisplayData(id);
    if (pos) s.getCamera().animate({ x: pos.x, y: pos.y, ratio: 0.35 }, { duration: 500 });
  };

  const exportPng = () => {
    const s = sigmaRef.current;
    if (!s) return;
    // WebGL buffers are cleared after each frame: re-render and copy in the same task
    s.refresh();
    const { width, height } = s.getDimensions();
    const ratio = window.devicePixelRatio || 1;
    const out = document.createElement("canvas");
    out.width = width * ratio; out.height = height * ratio;
    const ctx = out.getContext("2d")!;
    ctx.fillStyle = document.documentElement.classList.contains("dark") ? "#14130f" : "#fffdf8";
    ctx.fillRect(0, 0, out.width, out.height);
    const canvases = s.getCanvases();
    for (const key of ["edges", "nodes", "labels", "hovers", "hoverNodes"]) if (canvases[key]) ctx.drawImage(canvases[key], 0, 0, out.width, out.height);
    const a = document.createElement("a");
    a.href = out.toDataURL("image/png");
    a.download = `${project.name}-graph.png`;
    a.click();
  };
  const exportJson = () => {
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `${project.name}-graph.json`;
    a.click();
  };

  if (!project.summary) return <EmptyState icon={<Network />} title={t("graph.empty")} />;
  if (isLoading) return <Skeleton className="h-[640px]" />;
  if (error) return error instanceof Error && error.message.includes("run a check") ? <EmptyState icon={<Network />} title={t("graph.empty")} /> : <ErrorState error={error} onRetry={() => refetch()} />;
  if (!data) return null;

  const sel = selected ? nodesById.get(selected) : undefined;
  const allEdges = showDeps ? [...data.edges, ...depEdges] : data.edges;
  const neighbours = sel
    ? allEdges.filter((e) => e.source === sel.id || e.target === sel.id).map((e) => ({ e, other: nodesById.get(e.source === sel.id ? e.target : e.source)! })).filter((x) => x.other)
    : [];
  const unitFor = (n: GraphNode) => report?.units.find((u) => u.file === n.file && u.line === n.line && u.claim_text === n.text);
  const matches = query ? data.nodes.filter((n) => n.label.toLowerCase().includes(query.toLowerCase())).slice(0, 8) : [];
  const toggleKind = (k: Kind) => setKinds((s) => { const n = new Set(s); if (n.has(k)) n.delete(k); else n.add(k); return n; });

  return (
    <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_340px]">
      <Card className="relative min-w-0 overflow-hidden">
        <div className="flex flex-wrap items-center gap-2 border-b p-3">
          <div className="relative w-full sm:w-64">
            <Search className="absolute top-2.5 left-3 size-4 text-muted-foreground" />
            <Input className="pl-9" placeholder={t("graph.search")} value={query} onChange={(e) => setQuery(e.target.value)} aria-label={t("graph.search")} data-testid="graph-search" />
            {matches.length > 0 && (
              <ul className="absolute top-10 z-20 w-80 rounded-lg bg-popover p-1 shadow-lift">
                {matches.map((n) => (
                  <li key={n.id}><button className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm hover:bg-accent cursor-pointer" onClick={() => { focusNode(n.id); setQuery(""); }}>
                    <span className="size-2 shrink-0 rounded-full" style={{ background: nodeColor(n, mode) }} /><span className="truncate">{cleanClaim(n.label)}</span><span className="ml-auto text-[10px] text-muted-foreground">{t(`graph.kindOne.${n.kind}`)}</span>
                  </button></li>
                ))}
              </ul>
            )}
          </div>
          <div className="w-[calc(50%-4px)] sm:w-40"><Select ariaLabel={t("graph.layout")} value={layout} onValueChange={(v) => setLayout(v as LayoutMode)} options={[{ value: "force", label: t("graph.force") }, { value: "section", label: t("graph.bySection") }, { value: "circular", label: t("graph.circular") }]} /></div>
          <div className="w-[calc(50%-4px)] sm:w-40"><Select ariaLabel={t("graph.colorBy")} value={mode} onValueChange={(v) => setMode(v as ColorMode)} options={[{ value: "verdict", label: t("graph.byVerdict") }, { value: "kind", label: t("graph.byKind") }, { value: "community", label: t("graph.byCommunity") }]} /></div>
          <Label className="text-xs font-normal"><Switch checked={labels} onCheckedChange={setLabels} />{t("graph.labels")}</Label>
          <Label className="text-xs font-normal"><Switch checked={showDeps} onCheckedChange={setShowDeps} data-testid="graph-deps" />{t("graph.dependencies")} <span className="text-muted-foreground tabular-nums">{depEdges.length}</span></Label>
          <div className="ml-auto flex items-center gap-1">
            <span className="mr-2 text-xs text-muted-foreground tabular-nums">{t("graph.stats", { nodes: data.nodes.length, edges: data.edges.length })}</span>
            <Tooltip content={t("graph.rebuild")}><Button variant="ghost" size="icon-sm" aria-label={t("graph.rebuild")} disabled={isFetching} onClick={async () => { await qc.fetchQuery({ queryKey: ["graph", project.id], queryFn: () => api.graph(project.id, true) }); }}><RefreshCw className={cn(isFetching && "animate-spin")} /></Button></Tooltip>
            <Tooltip content={t("graph.exportPng")}><Button variant="ghost" size="icon-sm" aria-label={t("graph.exportPng")} onClick={exportPng}><ImageIcon /></Button></Tooltip>
            <Tooltip content={t("graph.exportJson")}><Button variant="ghost" size="icon-sm" aria-label={t("graph.exportJson")} onClick={exportJson}><Download /></Button></Tooltip>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-4 border-b px-3 py-2 text-xs" role="group" aria-label={t("graph.show")}>
          <span className="text-muted-foreground">{t("graph.show")}:</span>
          {(["section", "claim", "work", "entity", ...(data.stats.counts.figure ? ["figure"] : [])] as Kind[]).map((k) => (
            <Label key={k} className="text-xs font-normal"><Checkbox checked={kinds.has(k)} onCheckedChange={() => toggleKind(k)} />
              <span className="size-2 rounded-full" style={{ background: k === "entity" && mode === "verdict" ? ENTITY_IN_VERDICT_MODE : k === "claim" && mode === "verdict" ? VERDICT_HEX.SUPPORTED : KIND_HEX[k] }} />{t(`graph.kinds.${k}`)} <span className="text-muted-foreground tabular-nums">{data.stats.counts[k] ?? 0}</span>
            </Label>
          ))}
        </div>
        <div className="relative">
          <div ref={container} className="h-[calc(100vh-330px)] min-h-[520px] w-full bg-[radial-gradient(circle_at_1px_1px,var(--border)_1px,transparent_0)] [background-size:22px_22px]" data-testid="graph-canvas" />
          <div ref={(el) => { overlays.current[0] = el; }} className="absolute right-3 bottom-3 flex flex-col gap-1 rounded-md border bg-card p-1">
            <Tooltip side="left" content={t("graph.zoomIn")}><Button variant="ghost" size="icon-sm" aria-label={t("graph.zoomIn")} onClick={() => sigmaRef.current?.getCamera().animatedZoom({ duration: 250 })}><Plus /></Button></Tooltip>
            <Tooltip side="left" content={t("graph.zoomOut")}><Button variant="ghost" size="icon-sm" aria-label={t("graph.zoomOut")} onClick={() => sigmaRef.current?.getCamera().animatedUnzoom({ duration: 250 })}><Minus /></Button></Tooltip>
            <Tooltip side="left" content={t("graph.reset")}><Button variant="ghost" size="icon-sm" aria-label={t("graph.reset")} onClick={() => { setSelected(null); sigmaRef.current?.getCamera().animatedReset({ duration: 300 }); }}><Maximize /></Button></Tooltip>
          </div>
          <div ref={(el) => { overlays.current[1] = el; }} className="pointer-events-none absolute bottom-3 left-3 max-w-[260px] rounded-md border bg-card/95 p-2.5 text-[11px]">
            <p className="mb-1.5 font-medium">{t("graph.legend")}</p>
            {showDeps && depEdges.length > 0 && (
              <ul className="mb-1.5 grid grid-cols-2 gap-x-3 gap-y-1" data-testid="graph-deps-legend">
                <li className="flex items-center gap-1.5"><span className="h-0.5 w-3" style={{ background: DEP_HEX }} />{t("graph.depActive")}</li>
                <li className="flex items-center gap-1.5"><span className="h-px w-3" style={{ background: DEP_HEX + "80" }} />{t("graph.depSuggested")}</li>
              </ul>
            )}
            {mode === "verdict" ? (
              <ul className="grid grid-cols-2 gap-x-3 gap-y-1">
                {(Object.keys(VERDICT_HEX) as (Verdict | "PENDING")[]).filter((v) => v !== "PENDING").map((v) => <li key={v} className="flex items-center gap-1.5"><span className="size-2 rounded-full" style={{ background: VERDICT_HEX[v] }} />{t(`verdict.${v}`)}</li>)}
                <li className="flex items-center gap-1.5"><span className="size-2 rounded-full" style={{ background: KIND_HEX.section }} />{t("graph.kinds.section")}</li>
                <li className="flex items-center gap-1.5"><span className="size-2 rounded-full" style={{ background: KIND_HEX.work }} />{t("graph.kinds.work")}</li>
                <li className="flex items-center gap-1.5"><span className="size-2 rounded-full" style={{ background: ENTITY_IN_VERDICT_MODE }} />{t("graph.entitiesLegend")}</li>
              </ul>
            ) : mode === "kind" ? (
              <ul className="grid grid-cols-2 gap-x-3 gap-y-1">
                {(["section", "claim", "work"] as Kind[]).map((k) => <li key={k} className="flex items-center gap-1.5"><span className="size-2 rounded-full" style={{ background: KIND_HEX[k] }} />{t(`graph.kinds.${k}`)}</li>)}
                {Object.entries(ETYPE_HEX).map(([k, c]) => <li key={k} className="flex items-center gap-1.5"><span className="size-2 rounded-full" style={{ background: c }} />{t(`graph.etypes.${k}`)}</li>)}
              </ul>
            ) : (
              <ul className="grid grid-cols-2 gap-x-3 gap-y-1">
                {[...new Set(data.nodes.map((n) => n.community))].sort((a, b) => a - b).slice(0, 10).map((c) => (
                  <li key={c} className="flex items-center gap-1.5"><span className="size-2 rounded-full" style={{ background: COMMUNITY[c % COMMUNITY.length] }} />{t("graph.community", { n: c + 1 })}</li>
                ))}
              </ul>
            )}
          </div>
        </div>
      </Card>

      <div className="space-y-4">
        <Card data-testid="graph-panel">
          {sel ? (
            <>
              <CardHeader className="flex-row items-start justify-between gap-2">
                <div className="min-w-0 space-y-1">
                  <p className="text-xs text-muted-foreground">{sel.kind === "entity" ? t(`graph.etypes.${sel.etype}`) : t(`graph.kindOne.${sel.kind}`)} · {t("graph.degree", { count: sel.degree })}</p>
                  <CardTitle className="text-base leading-snug break-words">{cleanClaim(sel.text || sel.label)}</CardTitle>
                </div>
                <Button variant="ghost" size="icon-sm" onClick={() => setSelected(null)} aria-label={t("app.close")}><X /></Button>
              </CardHeader>
              <CardContent className="space-y-4">
                {sel.kind === "claim" && (
                  <div className="space-y-2 text-sm">
                    {sel.verdict && <VerdictBadge verdict={sel.verdict} />}
                    <p className="font-mono text-xs text-muted-foreground">{sel.file}:{sel.line}{sel.role ? ` · ${t(`findings.role.${sel.role}`)}` : ""}</p>
                    {unitFor(sel) && <Button size="sm" variant="outline" asChild><Link to={`/projects/${project.id}/findings?f=${unitFor(sel)!.id}&all=1`}>{t("graph.openDetail")}</Link></Button>}
                  </div>
                )}
                {sel.kind === "figure" && (
                  <div className="space-y-2 text-xs text-muted-foreground">
                    {sel.png_sha ? <img src={`/api/projects/${project.id}/figures/${sel.png_sha}.png`} alt={sel.label} className="max-h-48 rounded-sm border bg-white" data-testid="graph-figure" /> : <p>{t("figures.notRendered")}</p>}
                    {sel.caption && <p>{sel.caption}</p>}
                    <p className="font-mono">{sel.file}:{sel.line}</p>
                  </div>
                )}
                {sel.kind === "work" && <p className="text-xs text-muted-foreground"><span className="font-mono">{sel.bib_key}</span>{sel.year ? ` · ${sel.year}` : ""} · {t(`sources.statusLabel.${sel.status}`, { defaultValue: sel.status })}</p>}
                <div>
                  <h4 className="mb-2 text-xs font-semibold tracking-wide text-muted-foreground uppercase">{t("graph.neighbours")}</h4>
                  <ul className="max-h-80 space-y-1 overflow-auto scrollbar-thin">
                    {neighbours.map(({ e, other }) => (
                      <li key={e.id}>
                        <button onClick={() => focusNode(other.id)} className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm hover:bg-accent cursor-pointer">
                          <span className="size-2 shrink-0 rounded-full" style={{ background: nodeColor(other, mode) }} />
                          <span className="min-w-0 flex-1 truncate">{cleanClaim(other.label)}</span>
                          <span className="shrink-0 text-[10px] text-muted-foreground">{t(`graph.edges.${e.kind}`, { defaultValue: e.kind })}</span>
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              </CardContent>
            </>
          ) : (
            <CardContent className="space-y-4 pt-5">
              <p className="text-sm text-muted-foreground">{t("graph.selectHint")}</p>
              {data.stats.top_entities.length > 0 && (
                <div>
                  <h4 className="mb-2 text-xs font-semibold tracking-wide text-muted-foreground uppercase">{t("graph.topEntities")}</h4>
                  <div className="flex flex-wrap gap-1.5">
                    {data.stats.top_entities.map((e) => (
                      <button key={e.id} onClick={() => focusNode(e.id)} className="flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs hover:bg-accent cursor-pointer">
                        <span className="size-2 rounded-full" style={{ background: mode === "verdict" ? ENTITY_IN_VERDICT_MODE : ETYPE_HEX[e.etype] ?? KIND_HEX.entity }} />{e.label}
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </CardContent>
          )}
        </Card>
        <Card>
          <CardHeader><CardTitle className="flex items-center gap-2 text-sm"><Terminal className="size-4" />{t("graph.mcpTitle")}</CardTitle></CardHeader>
          <CardContent className="space-y-2">
            <p className="text-xs text-muted-foreground">{t("graph.mcpBody")}</p>
            <pre className="overflow-x-auto rounded-md bg-muted p-2.5 font-mono text-[11px] whitespace-pre-wrap break-all">{`claude mcp add texclaim -- \\\n  texclaim mcp "${project.folder}"`}</pre>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
