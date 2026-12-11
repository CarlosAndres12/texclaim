import * as React from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { ArrowRight, FileArchive, FileCode2, FileJson, FileSearch, FileText, FileType2, ListChecks, MessageSquareText, Play, Table2 } from "lucide-react";
import type { IntegrityIssue, Project, Report, Verdict } from "@/lib/api";
import { api, shownVerdict, urls } from "@/lib/api";
import { Select } from "@/components/ui/select";
import { cleanClaim, displayKey, formatCost, formatDate, VERDICT_COLOR, VERDICTS } from "@/lib/utils";
import { Alert } from "@/components/ui/misc";
import { Loader2 } from "lucide-react";
import { translateNotice } from "@/lib/errors";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/misc";
import { EmptyState, VerdictBadge, VerdictBar, VerdictLegend, VerdictMark } from "@/components/common";
import { FixPlanLink } from "@/components/FixPlan";
import { useRun } from "../Project";
import { isNotFound, useOutline, useReport } from "./hooks";

function Structure({ pid }: { pid: string }) {
  const { t } = useTranslation();
  const { data, isLoading, error } = useOutline(pid);
  if (isLoading) return <Skeleton className="h-40" />;
  if (error || !data) return <p className="text-sm text-destructive">{error instanceof Error ? error.message : ""}</p>;
  const max = Math.max(1, ...data.sections.map((s) => s.cited + s.internal));
  return (
    <div className="space-y-3">
      <p className="text-xs leading-relaxed text-muted-foreground">
        {data.kind === "multi" ? (
          <span data-testid="manuscript-kind" data-kind="multi">{t("multi.count", { count: data.documents?.length ?? 0 })}</span>
        ) : (<>
          <span className="font-mono text-ink-2">{data.main}</span> · <span data-testid="manuscript-kind" data-kind={data.kind}>{data.kind === "latex" ? "LaTeX" : data.kind === "markdown" ? "Markdown" : data.kind === "docx" ? "Word" : data.kind}</span>
        </>)}
        {" · "}{t("overview.sectionsCount", { count: data.sections.length })} · {t("overview.citedClaims", { count: data.cited_claims })} · {t("overview.candidates", { count: data.internal_candidates })}
      </p>
      <ul className="space-y-1">
        {data.sections.map((s) => (
          <li key={s.title} className="grid grid-cols-[minmax(0,1fr)_96px] items-center gap-3 text-[13px] text-ink-2">
            <span className="truncate">{s.title}{s.role && !s.title.toLowerCase().startsWith(t(`findings.role.${s.role}`).toLowerCase().slice(0, 6)) && !s.title.toLowerCase().startsWith(s.role.slice(0, 6)) && <span className="ml-1.5 text-xs text-muted-foreground">({t(`findings.role.${s.role}`)})</span>}</span>
            <div className="flex h-1.5 gap-px overflow-hidden rounded-full bg-muted" title={`${s.cited} / ${s.internal}`}>
              <div className="bg-foreground/75" style={{ width: `${(s.cited / max) * 100}%` }} />
              <div className="bg-foreground/25" style={{ width: `${(s.internal / max) * 100}%` }} />
            </div>
          </li>
        ))}
      </ul>
      <div className="flex gap-4 text-xs text-muted-foreground">
        <span className="flex items-center gap-1.5"><span className="h-1.5 w-3 rounded-full bg-foreground/75" />{t("overview.citations")}</span>
        <span className="flex items-center gap-1.5"><span className="h-1.5 w-3 rounded-full bg-foreground/25" />{t("overview.internal")}</span>
      </div>
      {data.diagnostics.length > 0 && (
        <details className="text-xs text-muted-foreground">
          <summary className="cursor-pointer">{t("overview.diagnostics")} ({data.diagnostics.length})</summary>
          <ul className="mt-2 space-y-1">{data.diagnostics.map((d, i) => <li key={i}><code>{d.code}</code> {d.detail} {d.file && <span className="font-mono">{d.file}:{d.line}</span>}</li>)}</ul>
        </details>
      )}
    </div>
  );
}

const READABLE = /\.(pdf|docx|odt|rtf|epub|html?|xhtml|md|markdown|txt|csv|tsv|xlsx)$/i;

/** "Check everything against this document" (PLAN_V4 §6.5): one file of the project is the
 * reference; every statement is checked against it. */
function ReferenceDoc({ project }: { project: Project }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const run = useRun();
  const { data: files } = useQuery({ queryKey: ["files", project.id], queryFn: () => api.files(project.id) });
  const { data: outline } = useOutline(project.id);
  const current = project.settings.against ?? null;
  const choices = (files ?? []).filter((f) => READABLE.test(f.path) && f.path !== outline?.main
    && !f.path.startsWith("texclaim_") && !f.path.includes("_texclaim"));
  const [pick, setPick] = React.useState<string>(current ?? "");
  React.useEffect(() => { if (!pick && choices.length) setPick((choices.find((f) => /\.pdf$/i.test(f.path)) ?? choices[0]).path); }, [choices, pick]);
  const save = useMutation({
    mutationFn: (against: string | null) => api.saveSettings(project.id, { against }),
    onSuccess: (_, against) => {
      qc.invalidateQueries({ queryKey: ["project", project.id] });
      qc.invalidateQueries({ queryKey: ["outline", project.id] });
      if (against) { toast.success(t("against.saved")); run.start({}); }
    },
    onError: (e: Error) => toast.error(e.message),
  });
  return (
    <section className="space-y-2.5 border-t pt-6" data-testid="reference-doc">
      <h3 className="flex items-center gap-2 font-serif text-[17px] font-semibold"><FileSearch className="size-4 text-muted-foreground" />{t("against.title")}</h3>
      {current ? (
        <>
          <p className="text-sm text-ink-2" data-testid="against-current">{t("against.using", { file: current })}</p>
          <div className="flex flex-wrap gap-2">
            <Button size="sm" onClick={() => run.start({})} disabled={run.running}><Play />{t("project.checkNow")}</Button>
            <Button size="sm" variant="ghost" onClick={() => save.mutate(null)} disabled={run.running || save.isPending} data-testid="against-stop">{t("against.stop")}</Button>
          </div>
        </>
      ) : (
        <>
          <p className="text-xs leading-relaxed text-muted-foreground">{t("against.intro")}</p>
          {choices.length === 0 ? (
            <p className="text-xs text-muted-foreground">{t("against.none")}</p>
          ) : (
            <>
              <div data-testid="against-file">
                <Select value={pick} onValueChange={setPick} ariaLabel={t("against.pick")} placeholder={t("against.pick")}
                  options={choices.map((f) => ({ value: f.path, label: <span className="font-mono text-xs">{f.path}</span> }))} />
              </div>
              <Button size="sm" className="w-full" onClick={() => save.mutate(pick)} disabled={!pick || run.running || save.isPending} data-testid="against-run"><FileSearch />{t("against.run")}</Button>
            </>
          )}
        </>
      )}
    </section>
  );
}

/** The deterministic document checks (clause numbers, amounts, dates, terms, arithmetic, links). */
/** Multi-document projects (phase 30): every document with its counts; a row opens the
 * findings of that document. */
function DocumentsCard({ project, report }: { project: Project; report: Report }) {
  const { t } = useTranslation();
  const ds = report.documents;
  if (!ds?.documents.length) return null;
  return (
    <Card className="min-w-0 self-start" data-testid="documents-card">
      <CardHeader className="border-b pb-4">
        <CardTitle>{t("multi.title")}</CardTitle>
        <p className="text-xs text-muted-foreground">{t("multi.intro")}</p>
        <p className="flex flex-wrap gap-x-3 text-xs text-ink-2 tabular-nums">
          <span data-testid="documents-contradictions">{t("multi.contraCount", { count: ds.contradictions })}</span>
          <span>{t("multi.crossLinks", { count: ds.cross_document_links })}</span>
        </p>
      </CardHeader>
      <CardContent className="pt-2">
        <ul className="divide-y">
          {ds.documents.map((d) => (
            <li key={d.document} data-testid={`document-row-${d.document}`}>
              <Link to={`/projects/${project.id}/findings?doc=${encodeURIComponent(d.document)}`}
                className="-mx-2 flex flex-wrap items-baseline gap-x-3 gap-y-0.5 rounded-md px-2 py-2.5 transition-colors hover:bg-accent/60">
                <span className="min-w-0 flex-1 truncate font-mono text-[13px] text-foreground">{d.document}</span>
                <span className="text-xs text-muted-foreground tabular-nums">{t("multi.statements", { count: d.statements })}</span>
                <span className="text-xs tabular-nums" style={{ color: d.findings ? "var(--contradicted)" : undefined }}>{t("multi.findings", { count: d.findings })}</span>
                {d.contradictions > 0 && <span className="text-xs text-contradicted tabular-nums">{t("multi.contraCount", { count: d.contradictions })}</span>}
              </Link>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}

function DocChecks({ issues }: { issues: IntegrityIssue[] }) {
  const { t } = useTranslation();
  const list = issues.filter((i) => i.group === "document" && !i.suppressed);
  if (!list.length) return null;
  return (
    <Card className="min-w-0 self-start" data-testid="doc-checks">
      <CardHeader className="border-b pb-4">
        <CardTitle>{t("docChecks.title")}</CardTitle>
        <p className="text-xs text-muted-foreground">{t("docChecks.subtitle")}</p>
      </CardHeader>
      <CardContent className="pt-2">
        <ul className="divide-y text-sm">
          {list.map((i) => (
            <li key={i.id} className="py-2.5" data-testid={`doc-check-${i.code}`}>
              <p className="flex flex-wrap items-baseline gap-x-2">
                <span className={i.severity === "error" ? "text-[11px] font-semibold text-contradicted" : "text-[11px] font-semibold text-partial"}>{t(`sources.checks.code.${i.code}`, { defaultValue: i.code })}</span>
                {i.file && <span className="font-mono text-[11px] text-muted-foreground">{i.file}{i.line ? `:${i.line}` : ""}</span>}
              </p>
              <p className="mt-0.5 text-ink-2">{i.detail}</p>
            </li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}

export default function OverviewTab({ project }: { project: Project }) {
  const { t, i18n } = useTranslation();
  const run = useRun();
  const { data: report, isLoading, error } = useReport(project.id, !!project.summary);
  const s = project.summary;

  if (isLoading) return <div className="grid gap-4 md:grid-cols-4">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-28" />)}</div>;
  if ((!report || !s) && run.running) {
    return <EmptyState icon={<Loader2 className="animate-spin" />} title={t("run.running")} body={t("overview.firstRun")}
      action={<Button variant="outline" asChild><Link to={`/projects/${project.id}/run`}>{t("project.run")}</Link></Button>} />;
  }
  if (!report || isNotFound(error) || !s) {
    return (
      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_380px]">
        <EmptyState icon={<ListChecks />} title={t("project.notChecked")} body={t("project.startFirst")}
          action={<div className="flex gap-2"><Button onClick={() => run.start()} disabled={run.running}><Play />{t("project.checkNow")}</Button><Button variant="outline" asChild><Link to={`/projects/${project.id}/settings`}>{t("project.settings")}</Link></Button></div>} />
        <Card><CardHeader><CardTitle>{t("overview.structure")}</CardTitle></CardHeader><CardContent className="space-y-6"><Structure pid={project.id} /><ReferenceDoc project={project} /></CardContent></Card>
      </div>
    );
  }

  const cited: Partial<Record<Verdict, number>> = {};
  const internal: Partial<Record<Verdict, number>> = {};
  for (const u of report.units) {
    const bucket = u.claim_origin === "internal" ? internal : cited;
    bucket[shownVerdict(u)] = (bucket[shownVerdict(u)] ?? 0) + 1;
  }
  const flagged = report.findings.filter((f) => f.kind === "unit" && !f.suppressed).slice(0, 6);
  const cov = report.run.source_coverage;
  const covTotal = cov.full_text + cov.abstract_only + cov.none || 1;
  const downloads = [
    { fmt: "html", label: t("overview.reportHtml"), icon: <FileCode2 /> },
    { fmt: "docx", label: t("overview.reportDocx"), icon: <FileType2 /> },
    { fmt: "md", label: t("overview.reportMd"), icon: <FileText /> },
    { fmt: "json", label: t("overview.reportJson"), icon: <FileJson /> },
  ];

  const attention = s.findings;
  const ledger = [
    { label: t("overview.claims"), value: report.run.counts.claims, hint: t("overview.checksCount", { count: report.units.length }) },
    { label: t("overview.coverage"), value: covTotal && cov.full_text + cov.abstract_only + cov.none ? `${Math.round((cov.full_text / covTotal) * 100)}%` : "—",
      hint: `${cov.full_text} ${t("overview.fullText").toLowerCase()} · ${cov.abstract_only} ${t("overview.abstractOnly").toLowerCase()} · ${cov.none} ${t("overview.noSource").toLowerCase()}` },
    { label: t("overview.cost"), value: formatCost(report.run.llm_cost_usd), hint: `${t("overview.model")}: ${report.run.models.join(", ") || "—"}` },
  ];

  return (
    <div className="space-y-8">
      {run.running && <Alert variant="info"><Loader2 className="animate-spin" /><p>{t("overview.runningNote")}</p></Alert>}

      {/* The one thing this page says: how much needs the author's attention */}
      <section className="flex flex-col gap-6 lg:flex-row lg:items-end lg:justify-between" data-testid="overview-hero">
        <div className="min-w-0">
          {attention > 0 ? (
            <h2 className="flex flex-wrap items-baseline gap-x-3 font-serif">
              <span className="text-[56px] leading-none font-semibold tracking-[-0.03em] text-pencil tabular-nums">{attention}</span>
              <span className="text-[22px] leading-tight font-medium tracking-[-0.01em]">{t("overview.attention", { count: attention })}</span>
            </h2>
          ) : (
            <h2 className="flex items-baseline gap-3 font-serif text-[28px] leading-tight font-semibold tracking-[-0.015em]">
              <span className="text-supported">✓</span>{s.units ? t("overview.allClear") : t("run.noClaims")}
            </h2>
          )}
          <p className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-ink-2">
            {VERDICTS.filter((v) => (s.finding_verdicts?.[v] ?? 0) > 0).map((v) => (
              <span key={v} className="inline-flex items-center gap-1.5"><VerdictMark verdict={v} className="size-4 text-[11px]" />{t(`verdictCount.${v}`, { count: s.finding_verdicts![v] })}</span>
            ))}
            <span className="text-muted-foreground">{t("overview.checkedOn", { date: formatDate(report.run.finished_at, i18n.language) })}</span>
          </p>
          {attention > 0 && <div className="mt-4"><FixPlanLink project={project} /></div>}
          {report.changes && (report.changes.resolved.length + report.changes.new.length > 0) && (
            <details className="mt-3 text-sm text-ink-2" data-testid="changes">
              <summary className="cursor-pointer">
                {t("overview.since", { resolved: report.changes.resolved.length, added: report.changes.new.length, open: report.changes.persisting.length })}
              </summary>
              {report.changes.resolved.length > 0 && (
                <ul className="mt-2 space-y-1.5 border-l-2 border-supported/60 pl-3">
                  {report.changes.resolved.map((r, i) => (
                    <li key={i} className="text-[13px]">
                      <span className="font-serif">{cleanClaim(r.claim_text).slice(0, 140)}</span>{" "}
                      <span className="text-xs text-muted-foreground">
                        {r.how === "rewritten" ? t("overview.resolvedRewritten") : t("overview.resolvedVerdict", { verdict: t(`verdict.${r.verdict_now}`) })}
                        {" · "}<span className="font-mono">{r.file}:{r.line}</span>
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </details>
          )}
        </div>
        <dl className="grid grid-cols-1 divide-y border-y sm:grid-cols-3 sm:divide-x sm:divide-y-0 sm:py-3 lg:min-w-[480px]">
          {ledger.map((l) => (
            <div key={l.label} className="min-w-0 py-2.5 sm:px-4 sm:py-0 sm:first:pl-0">
              <dt className="text-[11px] font-semibold tracking-[0.06em] text-muted-foreground uppercase">{l.label}</dt>
              <dd className="mt-0.5 font-serif text-xl font-semibold tabular-nums">{l.value}</dd>
              <dd className="text-xs text-muted-foreground sm:truncate" title={l.hint}>{l.hint}</dd>
            </div>
          ))}
        </dl>
      </section>

      <div className="grid gap-8 lg:grid-cols-[minmax(0,1fr)_340px]">
        <div className="min-w-0 space-y-8 self-start">
        <DocumentsCard project={project} report={report} />
        <Card className="min-w-0 self-start">
          <CardHeader className="flex-row items-center justify-between border-b pb-4">
            <CardTitle>{t("overview.topFindings")}</CardTitle>
            <Button variant="ghost" size="sm" asChild><Link to={`/projects/${project.id}/findings`}>{t("overview.viewAll")}<ArrowRight /></Link></Button>
          </CardHeader>
          <CardContent className="pt-2">
            {flagged.length === 0 ? (
              <p className="py-6 text-sm text-ink-2">
                {(s.verdicts.SUPPORTED ?? 0) === s.units && s.units > 0 ? t("overview.noFindings") : s.units === 0 ? t("run.noClaims") : t("overview.noFlags")}
              </p>
            ) : (
              <ul className="divide-y">
                {flagged.map((f) => (
                  <li key={f.id}>
                    <Link to={`/projects/${project.id}/findings?f=${f.id}`} className="group -mx-2 block rounded-md px-2 py-4 transition-colors hover:bg-accent/60">
                      <div className="margin-note" style={{ ["--note" as string]: (f.effective_verdict ?? f.verdict) ? VERDICT_COLOR[(f.effective_verdict ?? f.verdict)!] : undefined }}>
                        {(f.effective_verdict ?? f.verdict) && <VerdictBadge verdict={(f.effective_verdict ?? f.verdict)!} />}
                        <p className="mt-1.5 line-clamp-2 font-serif text-[16px] leading-snug">{cleanClaim(f.claim_text || f.claim_latex)}</p>
                        <p className="mt-1.5 text-xs text-muted-foreground">
                          <span className="font-mono">{f.file}:{f.line}</span> · <span className="font-mono">{displayKey(f.bib_key, t("findings.selfSource"))}</span>
                          {f.role ? ` · ${t(`findings.role.${f.role}`)}` : ""}
                        </p>
                      </div>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
        <DocChecks issues={report.integrity} />
        </div>

        <aside className="space-y-8">
          <section className="space-y-4">
            <h3 className="font-serif text-[17px] font-semibold">{t("overview.verdicts")}</h3>
            {[[t("overview.citations"), cited], [t("overview.internal"), internal]].map(([label, counts]) => (
              <div key={label as string} className="space-y-2">
                <div className="flex items-baseline justify-between text-[13px]">
                  <span className="font-medium">{label as string}</span>
                  <span className="text-xs text-muted-foreground tabular-nums">{Object.values(counts as object).reduce((a: number, b) => a + (b as number), 0)}</span>
                </div>
                <VerdictBar counts={counts as Partial<Record<Verdict, number>>} />
                <VerdictLegend counts={counts as Partial<Record<Verdict, number>>} />
              </div>
            ))}
          </section>
          <section className="space-y-3 border-t pt-6">
            <h3 className="font-serif text-[17px] font-semibold">{t("overview.structure")}</h3>
            <Structure pid={project.id} />
          </section>
          <ReferenceDoc project={project} />
          <section className="space-y-2 border-t pt-6">
            <h3 className="flex items-center gap-2 font-serif text-[17px] font-semibold">{t("overview.downloads")}</h3>
            <ul className="text-sm">
              {downloads.map((d) => (
                <li key={d.fmt}>
                  <a href={urls.report(project.id, d.fmt)} download data-testid={`download-${d.fmt}`} className="flex items-center gap-2.5 rounded-md py-1.5 text-ink-2 hover:text-foreground [&_svg]:size-4 [&_svg]:text-muted-foreground">{d.icon}{d.label}</a>
                </li>
              ))}
              <li><a href={urls.commentsDocx(project.id)} download data-testid="download-comments-docx" title={t("overview.commentsHint")} className="flex items-center gap-2.5 rounded-md py-1.5 text-ink-2 hover:text-foreground [&_svg]:size-4 [&_svg]:text-muted-foreground"><MessageSquareText />{t("overview.commentsDocx")}</a></li>
              {report.compiled_pdf && (
                <li><a href={urls.annotated(project.id)} download data-testid="download-annotated" title={t("overview.annotatedHint", { file: report.compiled_pdf })} className="flex items-center gap-2.5 rounded-md py-1.5 text-ink-2 hover:text-foreground [&_svg]:size-4 [&_svg]:text-muted-foreground"><FileText />{t("overview.annotatedPdf")}</a></li>
              )}
              <li><a href={urls.matrix(project.id, "xlsx")} download data-testid="download-matrix" title={t("folder.matrixHint")} className="flex items-center gap-2.5 rounded-md py-1.5 text-ink-2 hover:text-foreground [&_svg]:size-4 [&_svg]:text-muted-foreground"><Table2 />{t("folder.matrix")}</a></li>
              <li><a href={urls.matrix(project.id, "csv")} download data-testid="download-matrix-csv" className="flex items-center gap-2.5 rounded-md py-1.5 text-ink-2 hover:text-foreground [&_svg]:size-4 [&_svg]:text-muted-foreground"><Table2 />{t("folder.matrixCsv")}</a></li>
              <li><a href={urls.sourcesZip(project.id)} download className="flex items-center gap-2.5 rounded-md py-1.5 text-ink-2 hover:text-foreground [&_svg]:size-4 [&_svg]:text-muted-foreground"><FileArchive />{t("overview.sourcesZip")}</a></li>
            </ul>
          </section>
          {report.run.notes.length > 0 && (
            <section className="space-y-1 border-t pt-6 text-xs text-muted-foreground">{report.run.notes.map((n, i) => <p key={i}>{translateNotice(n, t)}</p>)}</section>
          )}
        </aside>
      </div>
    </div>
  );
}
