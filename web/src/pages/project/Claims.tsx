import * as React from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { ListChecks, Search, SearchX } from "lucide-react";
import { api, type ClaimRow, type Placement, type Project } from "@/lib/api";
import { cn, VERDICT_COLOR } from "@/lib/utils";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/misc";
import { EmptyState, ErrorState, VerdictMark } from "@/components/common";
import { VerdictPicker } from "@/components/VerdictPicker";
import { DependencyPanel } from "@/components/DependencyPanel";
import { isNotFound, useReport } from "./hooks";

type Filter = "all" | "mine" | "flagged" | "unchecked";

function Rewritten({ pid, items }: { pid: string; items: Placement[] }) {
  const { t } = useTranslation();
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
              <span className="font-semibold" style={{ color: VERDICT_COLOR[p.verdict] }}>{t(`verdicts.label.${p.label}`)}</span>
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

function ClaimDetail({ c, project }: { c: ClaimRow; project: Project }) {
  const { t } = useTranslation();
  const sources = Object.entries(c.source_verdicts);
  return (
    <div className="space-y-3 border-t bg-well/40 px-4 py-3" data-testid="claim-detail">
      <VerdictPicker pid={project.id} claimKey={c.key} current={c.human} />
      <dl className="flex flex-wrap gap-x-6 gap-y-1 text-xs">
        <div className="flex gap-1.5"><dt className="text-muted-foreground">{t("claims.own")}</dt>
          <dd className="font-medium">{c.own_verdict ? t(`verdict.${c.own_verdict}`) : t("claims.notChecked")}{c.own_reason === "SOURCES_DISAGREE" ? ` · ${t("claims.disagree")}` : ""}</dd></div>
        {c.keys.length > 0 && <div className="flex gap-1.5"><dt className="text-muted-foreground">{t("claims.sources")}</dt><dd className="font-mono">{c.keys.join(", ")}</dd></div>}
        <div className="flex gap-1.5"><dt className="text-muted-foreground">{t("claims.key")}</dt><dd className="font-mono">{c.key}</dd></div>
      </dl>
      {sources.length > 0 && (
        <ul className="text-xs text-ink-2">
          {sources.map(([k, h]) => <li key={k}>{t("claims.sourceVerdict", { source: k, label: t(`verdicts.label.${h.label}`) })}{h.note ? ` — ${h.note}` : ""}</li>)}
        </ul>
      )}
      {c.units.length > 0 && (
        <div className="flex flex-wrap gap-2">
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

export default function ClaimsTab({ project }: { project: Project }) {
  const { t } = useTranslation();
  const [params, setParams] = useSearchParams();
  const { data: report, isLoading, error, refetch } = useReport(project.id, !!project.summary);
  const [query, setQuery] = React.useState("");
  const [filter, setFilter] = React.useState<Filter>((params.get("show") as Filter) || "all");
  const open = params.get("c");
  const toggle = (key: string) => setParams((p) => { if (p.get("c") === key) p.delete("c"); else p.set("c", key); return p; }, { replace: true });

  const claims = React.useMemo(() => report?.claims ?? [], [report]);
  const list = React.useMemo(() => {
    const q = query.trim().toLowerCase();
    return claims
      .filter((c) => filter === "all" || (filter === "mine" ? !!c.human || Object.keys(c.source_verdicts).length > 0
        : filter === "flagged" ? !!c.effective_verdict && c.effective_verdict !== "SUPPORTED" && c.effective_verdict !== "UNCHECKABLE"
        : !c.own_verdict))
      .filter((c) => !q || `${c.text} ${c.key} ${c.file} ${c.section}`.toLowerCase().includes(q));
  }, [claims, filter, query]);

  if (isLoading) return <Skeleton className="h-[600px]" />;
  if (isNotFound(error) || !report) return error && !isNotFound(error) ? <ErrorState error={error} onRetry={() => refetch()} /> : <EmptyState icon={<ListChecks />} title={t("project.notChecked")} body={t("project.startFirst")} />;
  const mine = claims.filter((c) => c.human || Object.keys(c.source_verdicts).length).length;

  return (
    <div className="space-y-4">
      {(report.reanchor?.length ?? 0) > 0 && <Rewritten pid={project.id} items={report.reanchor!} />}
      <Card className="overflow-hidden">
        <div className="flex flex-col gap-3 border-b p-4 md:flex-row md:items-center md:justify-between">
          <div className="flex flex-wrap gap-x-3.5 gap-y-1" role="group" aria-label={t("claims.filter")}>
            {(["all", "mine", "flagged", "unchecked"] as Filter[]).map((f) => (
              <button key={f} onClick={() => setFilter(f)} aria-pressed={filter === f} data-testid={`claims-${f}`}
                className={cn("-mb-px border-b-2 py-1.5 text-[13px] font-medium whitespace-nowrap transition-colors cursor-pointer", filter === f ? "border-foreground text-foreground" : "border-transparent text-muted-foreground hover:text-foreground")}>
                {t(`claims.filters.${f}`)}{f === "mine" && mine ? <span className="ml-1 font-serif font-bold text-pencil tabular-nums">{mine}</span> : null}
              </button>
            ))}
          </div>
          <div className="relative md:w-80">
            <Search className="absolute top-2.5 left-3 size-4 text-muted-foreground" />
            <Input placeholder={t("claims.search")} value={query} onChange={(e) => setQuery(e.target.value)} className="pl-9" aria-label={t("claims.search")} data-testid="claims-search" />
          </div>
        </div>
        <p className="border-b px-4 py-2 text-xs text-muted-foreground">{t("claims.hint")}</p>
        <ul className="divide-y" data-testid="claims-list">
          {list.length === 0 && <li className="flex flex-col items-center gap-2 p-8 text-center text-sm text-muted-foreground"><SearchX className="size-6" />{t("findings.empty")}</li>}
          {list.map((c) => {
            const v = c.effective_verdict;
            return (
              <li key={c.key} data-testid="claim-row" data-key={c.key} data-verdict={v ?? ""} data-source={c.verdict_source ?? ""}>
                <button onClick={() => toggle(c.key)} aria-expanded={open === c.key}
                  className={cn("flex w-full items-start gap-3 px-4 py-2.5 text-left transition-colors cursor-pointer", open === c.key ? "bg-accent" : "hover:bg-accent/50")}>
                  {v ? <VerdictMark verdict={v} className="mt-0.5 size-4 text-[11px]" /> : <span aria-hidden className="mt-0.5 inline-block size-4 shrink-0 rounded-sm border border-dashed border-input" />}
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
                  {c.verdict_source === "human" && <span className="shrink-0 rounded-sm bg-well px-1.5 text-[11px] text-ink-2" data-testid="claim-yours">{t("verdicts.yours")}: {t(`verdicts.label.${c.human!.label}`)}</span>}
                </button>
                {open === c.key && <ClaimDetail c={c} project={project} />}
              </li>
            );
          })}
        </ul>
      </Card>
    </div>
  );
}
