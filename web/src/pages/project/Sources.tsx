import * as React from "react";
import { useTranslation } from "react-i18next";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { AlertCircle, AlertTriangle, BookMarked, Copy, Download, ExternalLink, Eye, FileArchive, Globe, Info, ListChecks, Search, Upload } from "lucide-react";
import { api, urls, type BibCorrection, type IntegrityIssue, type Project, type SourceRow, type Verdict } from "@/lib/api";
import { cn, copyText, displayKey, VERDICTS } from "@/lib/utils";
import { friendlyError } from "@/lib/errors";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Skeleton, Tooltip } from "@/components/ui/misc";
import { EmptyState, ErrorState, PageHeader, VerdictMark } from "@/components/common";
import { PdfViewer } from "@/components/PdfViewer";
import { useReport } from "./hooks";
import { FolderPanel } from "./Folder";
import { AttributionsPanel } from "./Attributions";

const STATUS_TONE: Record<string, string> = {
  FULL_TEXT: "text-foreground border-input bg-well",
  ABSTRACT_ONLY: "text-ink-2 border-dashed border-input",
};

type Severity = "error" | "warning" | "info";
const UNVERIFIED = "METADATA_UNVERIFIED";
const SEVERITIES: Severity[] = ["error", "warning", "info"];
const SEV_TONE: Record<Severity, string> = {
  error: "text-contradicted border-contradicted/40 bg-contradicted/10",
  warning: "text-partial border-partial/40 bg-partial/10",
  info: "text-muted-foreground border-border bg-well",
};
const SEV_ICON: Record<Severity, React.ReactNode> = {
  error: <AlertCircle className="size-3.5" />,
  warning: <AlertTriangle className="size-3.5" />,
  info: <Info className="size-3.5" />,
};
const sevOf = (s: string): Severity => (SEVERITIES as string[]).includes(s) ? (s as Severity) : "info";
const SHOWN = 8;

function IssueChip({ issue }: { issue: IntegrityIssue }) {
  const { t } = useTranslation();
  const sev = sevOf(issue.severity);
  return (
    <Tooltip content={issue.detail}>
      <span className={cn("inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[11px] font-medium", SEV_TONE[sev])} data-testid={`issue-${issue.code}`}>
        {SEV_ICON[sev]}{t(`sources.checks.code.${issue.code}`, { defaultValue: issue.code })}
      </span>
    </Tooltip>
  );
}

function IntegrityPanel({ issues, onKey, offline }: { issues: IntegrityIssue[] | undefined; onKey: (key: string) => void; offline: boolean }) {
  const { t } = useTranslation();
  const [sev, setSev] = React.useState<Severity | "all">("all");
  const [open, setOpen] = React.useState(false);
  // Entries nobody could compare are one line, not one row each
  const unverified = (issues ?? []).filter((i) => !i.suppressed && i.code === UNVERIFIED);
  const active = (issues ?? []).filter((i) => !i.suppressed && i.code !== UNVERIFIED);
  const counts = Object.fromEntries(SEVERITIES.map((s) => [s, active.filter((i) => sevOf(i.severity) === s).length])) as Record<Severity, number>;
  const list = active.filter((i) => sev === "all" || sevOf(i.severity) === sev);
  const shown = open ? list : list.slice(0, SHOWN);
  return (
    <Card className="p-4" data-testid="integrity-panel">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="flex items-center gap-2 font-serif text-[17px] font-semibold"><ListChecks className="size-4 text-muted-foreground" />{t("sources.checks.title")}</h2>
          <p className="mt-0.5 text-xs text-muted-foreground">{t("sources.checks.subtitle")}</p>
        </div>
        {issues && active.length > 0 && (
          <div className="flex flex-wrap gap-1" role="group" aria-label={t("sources.checks.title")}>
            <Button size="sm" variant={sev === "all" ? "secondary" : "ghost"} onClick={() => setSev("all")}>{t("sources.checks.all")} <span className="tabular-nums">{active.length}</span></Button>
            {SEVERITIES.filter((s) => counts[s]).map((s) => (
              <Button key={s} size="sm" variant={sev === s ? "secondary" : "ghost"} onClick={() => setSev(s)} data-testid={`sev-${s}`}>
                <span className={cn("inline-flex items-center", SEV_TONE[s].split(" ")[0])}>{SEV_ICON[s]}</span>{t(`sources.checks.severity.${s}`)} <span className="tabular-nums">{counts[s]}</span>
              </Button>
            ))}
          </div>
        )}
      </div>
      {unverified.length > 0 && (sev === "all" || sev === "info") && (
        <p className="mt-3 flex flex-wrap items-baseline gap-x-2 gap-y-1 rounded-md bg-well px-3 py-2 text-sm text-ink-2" data-testid="unverified-summary">
          <Info className="size-3.5 shrink-0 self-center text-muted-foreground" />
          <span>{t(offline ? "sources.checks.unverifiedOffline" : "sources.checks.unverified", { count: unverified.length })}:</span>
          {unverified.map((i) => (
            <button key={i.id} type="button" className="font-mono text-xs underline decoration-border underline-offset-2 hover:decoration-foreground" onClick={() => onKey(i.bib_key!)}>{displayKey(i.bib_key, "")}</button>
          ))}
        </p>
      )}
      {!issues ? (
        <p className="mt-3 text-sm text-muted-foreground">{t("sources.checks.noReport")}</p>
      ) : active.length === 0 ? (
        unverified.length ? null :
        <p className="mt-3 text-sm text-muted-foreground">{t("sources.checks.none")}</p>
      ) : (
        <ul className="mt-3 divide-y text-sm">
          {shown.map((i) => (
            <li key={i.id} className="flex flex-wrap items-baseline gap-x-2 gap-y-1 py-2">
              <IssueChip issue={i} />
              {i.bib_key && (
                <Tooltip content={t("sources.checks.showKey")}>
                  <button type="button" className="font-mono text-xs text-foreground underline decoration-border underline-offset-2 hover:decoration-foreground" onClick={() => onKey(i.bib_key!)}>{displayKey(i.bib_key, "")}</button>
                </Tooltip>
              )}
              <span className="min-w-0 flex-1 break-words text-muted-foreground">{i.detail}</span>
              {i.file && <span className="font-mono text-[11px] text-muted-foreground">{i.file}{i.line ? `:${i.line}` : ""}</span>}
            </li>
          ))}
        </ul>
      )}
      {list.length > SHOWN && (
        <Button size="sm" variant="ghost" className="mt-1" onClick={() => setOpen(!open)}>
          {open ? t("sources.checks.less") : t("sources.checks.more", { n: list.length - SHOWN })}
        </Button>
      )}
    </Card>
  );
}

function CorrectionsPanel({ project, items, onKey }: { project: Project; items: BibCorrection[]; onKey: (key: string) => void }) {
  const { t } = useTranslation();
  const copy = async (text: string) => { if (await copyText(text)) toast.success(t("sources.checks.corrections.copied")); else toast.error(t("app.copyFailed")); };
  return (
    <Card className="p-4" data-testid="corrections-panel">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="font-serif text-[17px] font-semibold">{t("sources.checks.corrections.title")}</h2>
          <p className="mt-0.5 max-w-2xl text-xs text-muted-foreground">{t("sources.checks.corrections.body")}</p>
        </div>
        <Button variant="outline" size="sm" asChild>
          <a href={urls.corrections(project.id)} download data-testid="download-corrections"><Download />{t("sources.checks.corrections.download")}</a>
        </Button>
      </div>
      <ul className="mt-3 divide-y">
        {items.map((c) => (
          <li key={c.bib_key} className="py-3" data-testid={`correction-${c.bib_key}`}>
            <div className="flex flex-wrap items-baseline gap-x-2">
              <button type="button" className="font-mono text-xs underline decoration-border underline-offset-2 hover:decoration-foreground" onClick={() => onKey(c.bib_key)}>{displayKey(c.bib_key, "")}</button>
              <span className="text-xs text-muted-foreground">{t("sources.checks.corrections.from", { source: c.source })}{c.bib_file ? ` · ${c.bib_file}${c.line ? `:${c.line}` : ""}` : ""}</span>
              <Button variant="ghost" size="sm" className="ml-auto h-7" onClick={() => copy(c.bibtex)}><Copy />{t("sources.checks.corrections.copy")}</Button>
            </div>
            <table className="mt-1.5 w-full max-w-4xl table-fixed text-[13px]">
              <thead className="sr-only"><tr><th>{t("sources.checks.corrections.field")}</th><th>{t("sources.checks.corrections.yours")}</th><th>{t("sources.checks.corrections.suggested")}</th></tr></thead>
              <tbody>
                {Object.entries(c.fields).map(([name, [old, now]]) => (
                  <tr key={name} className="align-baseline">
                    <td className="w-24 py-0.5 pr-3 align-top font-mono text-[11px] leading-5 text-muted-foreground">{name}</td>
                    <td className="py-0.5 pr-4 align-top break-words text-muted-foreground">{old ? <span className="line-through decoration-pencil/60">{old}</span> : <span className="italic text-faint">{t("sources.checks.corrections.missing")}</span>}</td>
                    <td className="py-0.5 align-top break-words text-foreground">{now}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </li>
        ))}
      </ul>
    </Card>
  );
}

function UploadButton({ project, row }: { project: Project; row: SourceRow }) {
  const { t } = useTranslation();
  const ref = React.useRef<HTMLInputElement>(null);
  const qc = useQueryClient();
  const up = useMutation({
    mutationFn: (f: File) => api.uploadSourcePdf(project.id, row.bib_key, f),
    onSuccess: () => { toast.success(t("sources.uploaded")); qc.invalidateQueries({ queryKey: ["sources", project.id] }); },
    onError: (e: Error) => toast.error(friendlyError(e, t)),
  });
  return (
    <>
      <Tooltip content={row.file_kind === "pdf" ? t("sources.replacePdf") : t("sources.uploadPdf")}>
        <Button variant="ghost" size="icon-sm" onClick={() => ref.current?.click()} aria-label={`${t("sources.uploadPdf")} ${row.bib_key}`} disabled={up.isPending} data-testid={`upload-${row.bib_key}`}><Upload /></Button>
      </Tooltip>
      <input ref={ref} type="file" accept="application/pdf,.pdf" hidden onChange={(e) => { const f = e.target.files?.[0]; if (f) up.mutate(f); e.target.value = ""; }} />
    </>
  );
}

export default function SourcesTab({ project }: { project: Project }) {
  const { t } = useTranslation();
  const { data, isLoading, error, refetch } = useQuery({ queryKey: ["sources", project.id], queryFn: () => api.sources(project.id), retry: false });
  const [filter, setFilter] = React.useState("");
  const [view, setView] = React.useState<SourceRow | null>(null);
  const [text, setText] = React.useState<string | null>(null);
  const { data: report } = useReport(project.id, !!project.summary);
  const byKey = React.useMemo(() => {
    const m = new Map<string, IntegrityIssue[]>();
    for (const i of report?.integrity ?? []) if (i.bib_key && !i.suppressed && i.code !== UNVERIFIED) m.set(i.bib_key, [...(m.get(i.bib_key) ?? []), i]);
    return m;
  }, [report]);

  React.useEffect(() => {
    setText(null);
    if (view && view.file_kind !== "pdf") fetch(urls.sourceFile(project.id, view.bib_key)).then((r) => r.text()).then(setText).catch(() => setText(""));
  }, [view, project.id]);

  if (isLoading) return <Skeleton className="h-96" />;
  if (error) return <ErrorState error={error} onRetry={() => refetch()} />;
  const folders = <><FolderPanel project={project} report={report ?? null} /><AttributionsPanel project={project} /></>;
  if (!data?.length) return (
    <div className="space-y-4">
      {folders}
      <EmptyState icon={<BookMarked />} title={project.summary ? t("sources.noCitations") : t("sources.empty")} />
    </div>
  );

  const q = filter.toLowerCase();
  const rows = data.filter((r) => !q || `${r.bib_key} ${r.title ?? ""} ${r.authors.join(" ")}`.toLowerCase().includes(q));
  const statusLabel = (s: string) => t(`sources.statusLabel.${s}`, { defaultValue: s });

  return (
    <div className="space-y-4">
      <PageHeader title={t("sources.title")} description={t("sources.subtitle")}
        actions={<Button variant="outline" asChild><a href={urls.sourcesZip(project.id)} download><FileArchive />{t("sources.downloadAll")}</a></Button>} />
      {folders}
      <IntegrityPanel issues={report?.integrity} onKey={(k) => setFilter(k)} offline={!!project.settings.offline} />
      {!!report?.bib_corrections?.length && <CorrectionsPanel project={project} items={report.bib_corrections} onKey={(k) => setFilter(k)} />}
      <div className="relative max-w-sm">
        <Search className="absolute top-2.5 left-3 size-4 text-muted-foreground" />
        <Input className="pl-9" placeholder={t("sources.filter")} value={filter} onChange={(e) => setFilter(e.target.value)} aria-label={t("sources.filter")} />
      </div>
      <Card className="overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-sm" data-testid="sources-table">
            <thead className="border-b bg-well text-left text-[11px] font-semibold tracking-[0.06em] uppercase text-muted-foreground">
              <tr>
                <th className="px-4 py-2.5 font-medium">{t("sources.work")}</th>
                <th className="px-4 py-2.5 font-medium">{t("sources.status")}</th>
                <th className="hidden px-4 py-2.5 font-medium md:table-cell">{t("sources.results")}</th>
                <th className="px-4 py-2.5 text-right font-medium">{t("sources.file")}</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {rows.map((r) => (
                <tr key={r.bib_key} className="hover:bg-accent/40">
                  <td className="max-w-[460px] px-4 py-3">
                    <div className="font-medium leading-snug">{r.title || displayKey(r.bib_key, "")}</div>
                    <div className="mt-0.5 flex flex-wrap gap-x-2 text-xs text-muted-foreground">
                      <span className="font-mono">{displayKey(r.bib_key, "")}</span>
                      {r.authors.length > 0 && <span>{r.authors.slice(0, 3).join(", ")}{r.authors.length > 3 ? " et al." : ""}</span>}
                      {r.year && <span>{r.year}</span>}
                    </div>
                    {byKey.has(r.bib_key) && (
                      <div className="mt-1.5 flex flex-wrap gap-1" data-testid={`issues-${r.bib_key}`}>
                        {byKey.get(r.bib_key)!.map((i) => <IssueChip key={i.id} issue={i} />)}
                      </div>
                    )}
                  </td>
                  <td className="px-4 py-3">
                    <Badge variant="outline" className={cn(STATUS_TONE[r.status])}>{statusLabel(r.status)}</Badge>
                    {r.provider && <div className="mt-1 text-[11px] text-muted-foreground">{t(`sources.provider.${r.provider}`, { defaultValue: r.provider })}{r.version ? ` · ${t(`sources.version.${r.version}`, { defaultValue: r.version })}` : ""}</div>}
                  </td>
                  <td className="hidden px-4 py-3 md:table-cell">
                    <div className="flex flex-wrap gap-2">
                      {VERDICTS.filter((v) => r.verdicts[v]).map((v: Verdict) => (
                        <Tooltip key={v} content={t(`verdict.${v}`)}><span className="flex items-center gap-1 text-xs tabular-nums"><VerdictMark verdict={v} className="size-4 text-[11px]" />{r.verdicts[v]}</span></Tooltip>
                      ))}
                    </div>
                  </td>
                  <td className="px-4 py-3">
                    <div className="flex flex-wrap items-center justify-end gap-0.5">
                      <span className="mr-2 hidden text-xs text-muted-foreground sm:inline">{t(`sources.kind.${r.file_kind}`)}</span>
                      {r.file_kind !== "none" && (
                        <>
                          <Tooltip content={r.file_kind === "pdf" ? t("sources.viewPdf") : t("sources.viewText")}>
                            <Button variant="ghost" size="icon-sm" onClick={() => setView(r)} aria-label={`${t("sources.viewPdf")} ${r.bib_key}`} data-testid={`view-${r.bib_key}`}><Eye /></Button>
                          </Tooltip>
                          <Tooltip content={t("sources.downloadFile")}>
                            <Button variant="ghost" size="icon-sm" asChild><a href={urls.sourceFile(project.id, r.bib_key, true)} aria-label={`${t("sources.downloadFile")} ${r.bib_key}`}><Download /></a></Button>
                          </Tooltip>
                        </>
                      )}
                      <UploadButton project={project} row={r} />
                      {(r.landing_page || r.doi_url) && (
                        <Tooltip content={r.landing_page ? t("sources.landing") : t("sources.doi")}>
                          <Button variant="ghost" size="icon-sm" asChild><a href={r.landing_page || r.doi_url!} target="_blank" rel="noreferrer" aria-label={t("sources.landing")}>{r.landing_page ? <Globe /> : <ExternalLink />}</a></Button>
                        </Tooltip>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
      <Dialog open={!!view} onOpenChange={(o) => !o && setView(null)}>
        <DialogContent className="flex h-[90vh] max-w-5xl flex-col" closeLabel={t("app.close")}>
          <DialogHeader><DialogTitle className="pr-8 leading-snug">{view?.title || view?.bib_key}</DialogTitle></DialogHeader>
          {view && view.file_kind === "pdf" ? (
            <PdfViewer url={urls.sourceFile(project.id, view.bib_key)} className="min-h-0 flex-1" />
          ) : (
            <pre className="min-h-0 flex-1 overflow-auto rounded-lg bg-muted p-4 text-xs leading-relaxed whitespace-pre-wrap scrollbar-thin">{text ?? t("app.loading")}</pre>
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
}
