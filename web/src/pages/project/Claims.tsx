import * as React from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Link2, ListChecks, Loader2, RotateCw, Search, SearchX, Square } from "lucide-react";
import { api, CLAIM_KINDS, type ClaimKind, type ClaimRow, type Placement, type Project, type RecheckEstimate } from "@/lib/api";
import { cn, VERDICT_COLOR } from "@/lib/utils";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Progress, Skeleton } from "@/components/ui/misc";
import { EmptyState, ErrorState, VerdictMark } from "@/components/common";
import { VerdictPicker } from "@/components/VerdictPicker";
import { DependencyPanel } from "@/components/DependencyPanel";
import { Select } from "@/components/ui/select";
import { DocumentFilter, reportDocuments, useDocumentParam } from "@/components/Documents";
import { useRun } from "../Project";
import { isNotFound, useReport } from "./hooks";
import { useLabelName, useVerdictName } from "@/lib/profile";

type Filter = "all" | "mine" | "flagged" | "inherited" | "unchecked";

/** "about $0.02", "billed to your subscription", … */
export function costText(e: RecheckEstimate, t: (k: string, o?: Record<string, unknown>) => string) {
  if (e.billing === "subscription") return t("cascade.cost.subscription");
  if (e.billing === "local" || e.billing === "demo") return t("cascade.cost.free");
  if (e.cost_usd == null) return t("cascade.cost.unknown");
  return t("cascade.cost.usd", { usd: e.cost_usd < 0.01 ? "<0.01" : e.cost_usd.toFixed(2) });
}

/** The statements whose premises changed: offered for a re-check with their new context (R14). */
function RecheckOffer({ pid }: { pid: string }) {
  const { t } = useTranslation();
  const run = useRun();
  const nav = useNavigate();
  const { data } = useQuery({ queryKey: ["recheck", pid], queryFn: () => api.recheckEstimate(pid), retry: false });
  if (!data || !data.count || run.running) return null;
  return (
    <Card className="flex flex-wrap items-center gap-3 p-4" data-testid="recheck-offer" data-count={data.count}>
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium">{t("cascade.offerTitle", { count: data.count })}</p>
        <p className="text-xs text-muted-foreground">{t("cascade.offerBody")}</p>
      </div>
      <Button onClick={() => { run.start({ recheck: "cascaded" }); nav(`/projects/${pid}/run`); }} data-testid="recheck-cascaded">
        <RotateCw />{t("cascade.offerAction", { count: data.count, cost: costText(data, t) })}
      </Button>
    </Card>
  );
}

/** "Check links": the blind link checks as a background job, with the estimate shown first
 * (PLAN_LINKS C9). Disabled while another run is going. */
export function CheckLinks({ project }: { project: Project }) {
  const { t } = useTranslation();
  const run = useRun();
  const [open, setOpen] = React.useState(false);
  const [mine, setMine] = React.useState(false);
  const est = useQuery({ queryKey: ["links-estimate", project.id], queryFn: () => api.linksEstimate(project.id), enabled: open, retry: false, staleTime: 0 });
  const startEv = run.events.find((e) => e.type === "start");
  const linksJob = startEv?.kind === "links";
  React.useEffect(() => { if (!run.running) setMine(false); }, [run.running]);
  const busy = run.running && (linksJob || mine);
  const otherRun = run.running && !busy;
  const start = useMutation({
    mutationFn: () => api.checkLinks(project.id),
    onSuccess: () => { setOpen(false); setMine(true); run.follow(); },
    onError: (e: Error) => toast.error(e.message),
  });
  const batches = run.events.filter((e) => e.type === "batch");
  const last = batches[batches.length - 1];
  const done = linksJob && !run.running ? run.events.find((e) => e.type === "done") : undefined;
  const e = est.data;
  const cost = e && (e.billing === "subscription" ? (e.agent ? t("checkLinks.billedTo", { agent: e.agent }) : t("cascade.cost.subscription"))
    : e.billing === "local" || e.billing === "demo" || !e.calls ? t("cascade.cost.free")
    : e.cost_usd == null ? t("cascade.cost.unknown") : t("cascade.cost.usd", { usd: e.cost_usd < 0.01 ? "<0.01" : e.cost_usd.toFixed(2) }));
  return (
    <div className="flex flex-col items-end gap-1.5" data-testid="check-links-box">
      {busy ? (
        <div className="flex w-72 flex-col gap-1.5" data-testid="check-links-progress" aria-live="polite">
          <div className="flex items-center gap-2 text-xs">
            <Loader2 className="size-3.5 animate-spin text-primary" />
            <span className="flex-1 tabular-nums">{last && Number(last.total) ? t("checkLinks.progress", { done: last.done, total: last.total }) : t("checkLinks.starting")}</span>
            <Button variant="outline" size="sm" className="h-7 px-2 text-xs" onClick={run.cancel} data-testid="check-links-stop"><Square className="size-3" />{t("run.cancel")}</Button>
          </div>
          <Progress value={last && Number(last.total) ? (Number(last.done) / Number(last.total)) * 100 : 0} indeterminate={!(last && Number(last.total))} data-testid="check-links-bar" />
        </div>
      ) : (
        <Button variant="outline" size="sm" disabled={otherRun || start.isPending} onClick={() => setOpen((v) => !v)} aria-expanded={open}
          title={otherRun ? t(startEv?.recheck ? "checkLinks.waitingRecheck" : "checkLinks.waitingRun") : undefined} data-testid="check-links">
          <Link2 />{otherRun ? t(startEv?.recheck ? "checkLinks.waitingRecheck" : "checkLinks.waitingRun") : t("checkLinks.button")}
        </Button>
      )}
      {open && !busy && (
        <Card className="w-full max-w-md space-y-2 p-3 text-xs md:w-96" data-testid="check-links-estimate" data-calls={e?.calls ?? ""}>
          {est.isLoading && <Skeleton className="h-8" />}
          {est.error && <p className="text-destructive">{(est.error as Error).message}</p>}
          {e && !e.usable && (
            <p data-testid="check-links-no-model">{t("checkLinks.noModel")} <Link className="underline" to={`/projects/${project.id}/settings`}>{t("project.settings")}</Link></p>
          )}
          {e && e.usable && (
            <>
              <p className="text-ink-2">{e.calls
                ? t("checkLinks.estimate", { count: e.links, requests: t("checkLinks.requests", { count: e.calls }), minutes: e.minutes, cost })
                : t("checkLinks.allCached", { count: e.links })}</p>
              {!e.measured && <p className="text-muted-foreground" data-testid="check-links-unmeasured">{t("checkLinks.unmeasured", { model: e.model })}</p>}
              <div className="flex justify-end gap-2">
                <Button variant="ghost" size="sm" onClick={() => setOpen(false)}>{t("app.cancel")}</Button>
                <Button size="sm" disabled={start.isPending || run.running} onClick={() => start.mutate()} data-testid="check-links-start">{t("checkLinks.start")}</Button>
              </div>
            </>
          )}
        </Card>
      )}
      {done && !open && (
        <p className="text-right text-xs text-ink-2" data-testid="check-links-outcome" data-calls={String(done.calls ?? 0)}>
          {done.status === "interrupted" ? t("checkLinks.stopped") + " " : ""}
          {t("checkLinks.outcome", { verified: done.verified ?? 0, unsure: done.unsure ?? 0, rejected: done.not_confirmed ?? 0, requests: t("checkLinks.requests", { count: Number(done.calls ?? 0) }) })}
          {Number(done.unmeasured ?? 0) > 0 && <span className="block text-muted-foreground">{t("checkLinks.outcomeUnmeasured", { count: Number(done.unmeasured) })}</span>}
        </p>
      )}
    </div>
  );
}

/** Why an inherited verdict: the chain from this claim to the statement the failure comes from. */
export function Why({ c, labels, byKey }: { c: ClaimRow; labels: Record<string, string>; byKey: Record<string, ClaimRow> }) {
  const { t } = useTranslation();
  const verdictName = useVerdictName();
  const labelName = useLabelName();
  // "L90 ← L88 ← L52 (False, set by you)", in the interface language
  const rootText = (k: string) => {
    const r = byKey[k];
    if (r?.human) return `${labelName(r.human.label)}, ${t("cascade.setByYou")}`;
    return r?.effective_verdict ? `${verdictName(r.effective_verdict)}, ${t("cascade.ownCheck")}` : "";
  };
  const chain = (c.chain ?? []).map((path) => {
    const root = path[path.length - 1];
    const suffix = rootText(root);
    return path.map((k) => labels[k] ?? k).join(" ← ") + (suffix ? ` (${suffix})` : "");
  });
  const binding = (c.because ?? []).filter((b) => b.binding);
  const notes = c.notes ?? [];
  if (!chain.length && !binding.length && !notes.length) return null;
  return (
    <div className="space-y-1.5 rounded-md border border-dashed px-3 py-2 text-xs" data-testid="cascade-why">
      {c.verdict_source === "cascade" && <p className="font-semibold">{t("cascade.inheritedTitle")}</p>}
      {chain.map((line) => <p key={line} className="font-mono text-[12px]" data-testid="cascade-chain">{line}</p>)}
      {binding.length > 0 && !chain.length && (
        <p className="text-ink-2">{t("cascade.cappedBy", { labels: binding.map((b) => labels[b.premise] ?? b.premise).join(", ") })}</p>
      )}
      {notes.map((n, i) => (
        <p key={i} className="text-ink-2" data-testid="cascade-note" data-code={n.code}>
          {t(`cascade.notes.${n.code}`, { defaultValue: n.code })}
          {n.about?.length ? <span className="ml-1 font-mono text-[11px] text-muted-foreground">{n.about.map((k) => labels[k] ?? k).join(", ")}</span> : null}
        </p>
      ))}
      {c.recheck && <p className="text-muted-foreground">{t("cascade.offered")}</p>}
    </div>
  );
}

function KindPicker({ pid, c }: { pid: string; c: ClaimRow }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const m = useMutation({
    mutationFn: (k: ClaimKind | "clear") => api.setKind(pid, c.key, k),
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ["report", pid] });
      qc.invalidateQueries({ queryKey: ["recheck", pid] });
      const prev = r.previous?.kind ?? "clear";
      toast.success(t("cascade.kindSaved"), {
        action: { label: t("verdicts.undo"), onClick: () => api.setKind(pid, c.key, prev).then(() => qc.invalidateQueries({ queryKey: ["report", pid] })) },
      });
    },
    onError: (e: Error) => toast.error(e.message),
  });
  return (
    <div className="flex items-center gap-2 text-xs" title={t("cascade.kindHint")}>
      <span className="text-muted-foreground">{t("cascade.kind")}</span>
      <div className="w-44" data-testid="claim-kind">
        <Select ariaLabel={t("cascade.kind")} value={c.kind ?? "__none"}
          onValueChange={(v) => m.mutate(v === "__none" ? "clear" : (v as ClaimKind))}
          options={[{ value: "__none", label: c.claim_type ? t("profile.detected", { type: t(`cascade.kinds.${c.claim_type}`) }) : t("cascade.kinds.none") }, ...CLAIM_KINDS.map((k) => ({ value: k, label: t(`cascade.kinds.${k}`) }))]} />
      </div>
    </div>
  );
}

function Rewritten({ pid, items }: { pid: string; items: Placement[] }) {
  const { t } = useTranslation();
  const labelName = useLabelName();
  const qc = useQueryClient();
  const m = useMutation({
    mutationFn: (v: { target: string; action: "confirm" | "delete" }) => api.placeVerdict(pid, v),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["report", pid] }); toast.success(t("verdicts.saved")); },
    onError: (e: Error) => toast.error(e.message),
  });
  return (
    <Card className="space-y-3 p-4" data-testid="rewritten">
      <div>
        <h3 className="font-serif text-lg font-semibold">{t("claims.rewritten.title")}</h3>
        <p className="text-sm text-ink-2">{t("claims.rewritten.body")}</p>
      </div>
      <ul className="divide-y">
        {items.map((p) => (
          <li key={p.target} className="space-y-1.5 py-3" data-testid="placement" data-status={p.status}>
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="font-semibold" style={{ color: VERDICT_COLOR[p.verdict] }}>{labelName(p.label)}</span>
              <span className="rounded-sm bg-well px-1.5 text-ink-2">{t(`claims.rewritten.status.${p.status}`)}</span>
              {p.reason && p.reason !== "none" && <span className="text-muted-foreground">{t(`claims.rewritten.reason.${p.reason}`, { defaultValue: p.reason })}</span>}
              <span className="ml-auto font-mono text-[11px] text-muted-foreground">{p.target}</span>
            </div>
            <p className="font-serif text-[15px] text-muted-foreground line-through decoration-1">{p.old_text}</p>
            {p.candidate && <p className="font-serif text-[15px]">{p.new_text}</p>}
            <div className="flex gap-2 pt-1">
              {p.candidate && (
                <Button size="sm" variant={p.default_action === "delete" ? "outline" : "default"} disabled={m.isPending}
                  onClick={() => m.mutate({ target: p.target, action: "confirm" })} data-testid="placement-confirm">
                  {t("claims.rewritten.confirm")}
                </Button>
              )}
              <Button size="sm" variant={p.default_action === "delete" ? "default" : "outline"} disabled={m.isPending}
                onClick={() => m.mutate({ target: p.target, action: "delete" })} data-testid="placement-delete">
                {p.default_action === "delete" && p.candidate ? t("claims.rewritten.deleteFixed") : t("claims.rewritten.delete")}
              </Button>
            </div>
          </li>
        ))}
      </ul>
    </Card>
  );
}

function ClaimDetail({ c, project, labels, byKey }: { c: ClaimRow; project: Project; labels: Record<string, string>; byKey: Record<string, ClaimRow> }) {
  const { t } = useTranslation();
  const verdictName = useVerdictName();
  const labelName = useLabelName();
  const sources = Object.entries(c.source_verdicts);
  return (
    <div className="space-y-3 border-t bg-well/40 px-4 py-3" data-testid="claim-detail">
      <Why c={c} labels={labels} byKey={byKey} />
      <VerdictPicker pid={project.id} claimKey={c.key} current={c.human} />
      <KindPicker pid={project.id} c={c} />
      <dl className="flex flex-wrap gap-x-6 gap-y-1 text-xs">
        <div className="flex gap-1.5"><dt className="text-muted-foreground">{t("claims.own")}</dt>
          <dd className="font-medium">{c.own_verdict ? verdictName(c.own_verdict) : t("claims.notChecked")}{c.own_reason === "SOURCES_DISAGREE" ? ` · ${t("claims.disagree")}` : ""}</dd></div>
        {c.keys.length > 0 && <div className="flex gap-1.5"><dt className="text-muted-foreground">{t("claims.sources")}</dt><dd className="font-mono">{c.keys.join(", ")}</dd></div>}
        <div className="flex gap-1.5"><dt className="text-muted-foreground">{t("claims.key")}</dt><dd className="font-mono">{c.key}</dd></div>
      </dl>
      {sources.length > 0 && (
        <ul className="text-xs text-ink-2">
          {sources.map(([k, h]) => <li key={k}>{t("claims.sourceVerdict", { source: k, label: labelName(h.label) })}{h.note ? ` — ${h.note}` : ""}</li>)}
        </ul>
      )}
      {(c.units.length > 0 || (c.premises?.length ?? 0) + (c.dependents?.length ?? 0) > 0) && (
        <div className="flex flex-wrap gap-2">
          {(c.premises?.length ?? 0) + (c.dependents?.length ?? 0) > 0 && (
            <Button variant="link" size="sm" className="h-auto p-0 text-xs" asChild>
              <Link to={`/projects/${project.id}/dependencies?c=${encodeURIComponent(c.key)}`} data-testid="claim-show-deps">{t("deps.showInDeps")}</Link>
            </Button>
          )}
          {c.units.map((id) => (
            <Button key={id} variant="link" size="sm" className="h-auto p-0 text-xs" asChild>
              <Link to={`/projects/${project.id}/findings?all=1&f=${id}`}>{t("claims.openCheck", { id })}</Link>
            </Button>
          ))}
        </div>
      )}
      <DependencyPanel pid={project.id} claimKey={c.key} className="border-t pt-3" />
    </div>
  );
}

function scrollParent(el: HTMLElement): Element {
  for (let p = el.parentElement; p; p = p.parentElement) {
    const o = getComputedStyle(p).overflowY;
    if ((o === "auto" || o === "scroll") && p.scrollHeight > p.clientHeight) return p;
  }
  return document.scrollingElement ?? document.documentElement;
}

export default function ClaimsTab({ project }: { project: Project }) {
  const { t } = useTranslation();
  const labelName = useLabelName();
  const [params, setParams] = useSearchParams();
  const { data: report, isLoading, error, refetch } = useReport(project.id, !!project.summary);
  const [query, setQuery] = React.useState("");
  const [filter, setFilter] = React.useState<Filter>((params.get("show") as Filter) || "all");
  const [doc, setDoc] = useDocumentParam();
  const docs = reportDocuments(report);
  const open = params.get("c");
  // Opening a claim closes the one open above it; keep the clicked row where it was on screen,
  // or the list jumps and another claim ends up under the pointer.
  const anchor = React.useRef<{ key: string; top: number } | null>(null);
  const toggle = (key: string) => {
    const row = document.querySelector<HTMLElement>(`[data-testid="claim-row"][data-key="${CSS.escape(key)}"]`);
    anchor.current = row ? { key, top: row.getBoundingClientRect().top } : null;
    setParams((p) => { if (p.get("c") === key) p.delete("c"); else p.set("c", key); return p; }, { replace: true });
  };
  React.useLayoutEffect(() => {
    const a = anchor.current;
    anchor.current = null;
    const row = a && document.querySelector<HTMLElement>(`[data-testid="claim-row"][data-key="${CSS.escape(a.key)}"]`);
    if (!a || !row) return;
    const delta = row.getBoundingClientRect().top - a.top;
    if (Math.abs(delta) > 1) scrollParent(row).scrollBy({ top: delta, behavior: "instant" });
  }, [open]);

  const claims = React.useMemo(() => report?.claims ?? [], [report]);
  const list = React.useMemo(() => {
    const q = query.trim().toLowerCase();
    return claims
      .filter((c) => filter === "all" || (filter === "mine" ? !!c.human || Object.keys(c.source_verdicts).length > 0
        : filter === "flagged" ? !!c.effective_verdict && c.effective_verdict !== "SUPPORTED" && c.effective_verdict !== "UNCHECKABLE"
        : filter === "inherited" ? c.verdict_source === "cascade"
        : !c.own_verdict))
      .filter((c) => !doc || c.document === doc)
      .filter((c) => !q || `${c.text} ${c.key} ${c.file} ${c.section}`.toLowerCase().includes(q));
  }, [claims, filter, query, doc]);

  if (isLoading) return <Skeleton className="h-[600px]" />;
  if (isNotFound(error) || !report) return error && !isNotFound(error) ? <ErrorState error={error} onRetry={() => refetch()} /> : <EmptyState icon={<ListChecks />} title={t("project.notChecked")} body={t("project.startFirst")} />;
  const mine = claims.filter((c) => c.human || Object.keys(c.source_verdicts).length).length;
  const inherited = claims.filter((c) => c.verdict_source === "cascade").length;
  const labels = Object.fromEntries(claims.map((c) => [c.key, c.label ?? `L${c.line}`]));
  const byKey = Object.fromEntries(claims.map((c) => [c.key, c]));

  return (
    <div className="space-y-4">
      {(report.reanchor?.length ?? 0) > 0 && <Rewritten pid={project.id} items={report.reanchor!} />}
      <RecheckOffer pid={project.id} />
      <Card className="overflow-hidden">
        <div className="flex flex-col gap-3 border-b p-4 md:flex-row md:items-center md:justify-between">
          <div className="flex flex-wrap gap-x-3.5 gap-y-1" role="group" aria-label={t("claims.filter")}>
            {(["all", "mine", "flagged", "inherited", "unchecked"] as Filter[]).map((f) => (
              <button key={f} onClick={() => setFilter(f)} aria-pressed={filter === f} data-testid={`claims-${f}`}
                className={cn("-mb-px border-b-2 py-1.5 text-[13px] font-medium whitespace-nowrap transition-colors cursor-pointer", filter === f ? "border-foreground text-foreground" : "border-transparent text-muted-foreground hover:text-foreground")}>
                {t(`claims.filters.${f}`)}{f === "mine" && mine ? <span className="ml-1 font-serif font-bold text-pencil tabular-nums">{mine}</span> : null}
                {f === "inherited" && inherited ? <span className="ml-1 font-serif font-bold text-pencil tabular-nums">{inherited}</span> : null}
              </button>
            ))}
          </div>
          <DocumentFilter docs={docs} value={doc} onChange={setDoc} className="md:w-64" />
          <div className="relative md:w-80">
            <Search className="absolute top-2.5 left-3 size-4 text-muted-foreground" />
            <Input placeholder={t("claims.search")} value={query} onChange={(e) => setQuery(e.target.value)} className="pl-9" aria-label={t("claims.search")} data-testid="claims-search" />
          </div>
        </div>
        <div className="flex flex-col gap-2 border-b px-4 py-2 md:flex-row md:items-start md:justify-between">
          <p className="pt-1 text-xs text-muted-foreground">{t("claims.hint")}</p>
          <CheckLinks project={project} />
        </div>
        <ul className="divide-y" data-testid="claims-list">
          {list.length === 0 && <li className="flex flex-col items-center gap-2 p-8 text-center text-sm text-muted-foreground"><SearchX className="size-6" />{t("findings.empty")}</li>}
          {list.map((c) => {
            const v = c.effective_verdict;
            return (
              <li key={c.key} data-testid="claim-row" data-key={c.key} data-verdict={v ?? ""} data-source={c.verdict_source ?? ""}>
                <button onClick={() => toggle(c.key)} aria-expanded={open === c.key}
                  className={cn("flex w-full items-start gap-3 px-4 py-2.5 text-left transition-colors cursor-pointer", open === c.key ? "bg-accent" : "hover:bg-accent/50")}>
                  {v ? <VerdictMark verdict={v} hatched={c.verdict_source === "cascade"} className="mt-0.5 size-4 text-[11px]" /> : <span aria-hidden className="mt-0.5 inline-block size-4 shrink-0 rounded-sm border border-dashed border-input" />}
                  <span className="min-w-0 flex-1">
                    <span className="block font-serif text-[15px] leading-snug">{c.text}</span>
                    <span className="mt-0.5 flex flex-wrap gap-x-3 font-mono text-[11px] text-muted-foreground">
                      <span>{c.file}:{c.line}</span>
                      {c.section && <span className="font-sans">{c.section}</span>}
                    </span>
                  </span>
                  {((c.premises?.length ?? 0) + (c.dependents?.length ?? 0)) > 0 && (
                    <span className="shrink-0 font-mono text-[11px] text-muted-foreground tabular-nums" data-testid="claim-links"
                      title={t("links.reliesOn") + ` ${c.premises?.length ?? 0} · ` + t("links.usedBy") + ` ${c.dependents?.length ?? 0}`}>
                      ↑{c.premises?.length ?? 0} ↓{c.dependents?.length ?? 0}
                    </span>
                  )}
                  {c.verdict_source === "cascade" && (
                    <span className="shrink-0 rounded-sm border border-dashed px-1.5 text-[11px] text-ink-2" data-testid="claim-inherited"
                      title={(c.chain ?? []).map((p) => p.map((k) => labels[k] ?? k).join(" ← ")).join("\n")}>{t("cascade.inherited")} · {t("cascade.why")}</span>
                  )}
                  {c.verdict_source === "human" && <span className="shrink-0 rounded-sm bg-well px-1.5 text-[11px] text-ink-2" data-testid="claim-yours">{t("verdicts.yours")}: {labelName(c.human!.label)}</span>}
                </button>
                {open === c.key && <ClaimDetail c={c} project={project} labels={labels} byKey={byKey} />}
              </li>
            );
          })}
        </ul>
      </Card>
    </div>
  );
}
