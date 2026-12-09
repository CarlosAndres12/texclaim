import * as React from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { AlertTriangle, Eye, FolderOpen, Loader2, RefreshCw, ShieldCheck, Square } from "lucide-react";
import { api, type CorpusDocument, type DocViewItem, type Project, type Report, type Verdict } from "@/lib/api";
import { cn, cleanQuote } from "@/lib/utils";
import { friendlyError } from "@/lib/errors";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Progress, Skeleton } from "@/components/ui/misc";
import { VerdictMark } from "@/components/common";
import { useRun } from "../Project";

const GROUPS = ["contradicts", "partial", "supports", "not_found", "other"] as const;

function DocStatus({ d }: { d: CorpusDocument }) {
  const { t } = useTranslation();
  if (d.exclude) return <Badge variant="outline" className="border-dashed text-muted-foreground">{t("folder.excluded")}</Badge>;
  if (d.superseded_by) return <Badge variant="outline" className="border-dashed text-muted-foreground" title={d.superseded_by}>{t("folder.superseded")}</Badge>;
  return (
    <span className="flex flex-wrap gap-1">
      {d.authoritative && <Badge variant="outline">{t("folder.authoritative")}</Badge>}
      {d.amendment && <Badge variant="outline" title={d.amends.join(", ")}>{t("folder.amendment")}</Badge>}
      {!d.authoritative && !d.amendment && <span className="text-xs text-muted-foreground">{t("folder.used")}</span>}
    </span>
  );
}

function DateField({ d, onSave }: { d: CorpusDocument; onSave: (v: string | null) => void }) {
  const { t } = useTranslation();
  const [v, setV] = React.useState(d.date ?? "");
  React.useEffect(() => setV(d.date ?? ""), [d.date]);
  return (
    <Input className="h-7 w-28 font-mono text-xs" aria-label={`${t("folder.date")} ${d.ref}`} placeholder="YYYY-MM-DD" value={v}
      onChange={(e) => setV(e.target.value)}
      onBlur={() => { if (v !== (d.date ?? "")) onSave(v.trim() || null); }} />
  );
}

/** "What does this document support or contradict?" (PLAN_V4 §6.9) */
export function DocumentView({ project, doc, onClose }: { project: Project; doc: string | null; onClose: () => void }) {
  const { t } = useTranslation();
  const { data, isLoading, error } = useQuery({
    queryKey: ["doc-view", project.id, doc], queryFn: () => api.documentView(project.id, doc!), enabled: !!doc, retry: false,
  });
  const count = data ? GROUPS.reduce((n, g) => n + data[g].length, 0) : 0;
  return (
    <Dialog open={!!doc} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="flex max-h-[90vh] max-w-3xl flex-col" closeLabel={t("app.close")}>
        <DialogHeader><DialogTitle className="pr-8 font-mono text-base leading-snug">{doc}</DialogTitle></DialogHeader>
        <div className="min-h-0 flex-1 space-y-4 overflow-auto pr-1 scrollbar-thin" data-testid="document-view">
          {isLoading && <Skeleton className="h-40" />}
          {error && <p className="text-sm text-muted-foreground">{friendlyError(error as Error, t)}</p>}
          {data && (
            <>
              <p className="text-sm text-muted-foreground">{t("folder.viewIntro", { count })}</p>
              {GROUPS.filter((g) => data[g].length).map((g) => (
                <section key={g} className="space-y-2">
                  <h3 className="text-[11px] font-semibold tracking-[0.06em] text-muted-foreground uppercase">{t(`folder.groups.${g}`)} · {data[g].length}</h3>
                  <ul className="space-y-2">
                    {data[g].map((x: DocViewItem) => (
                      <li key={x.id} className="rounded-md border p-3 text-sm">
                        <div className="flex items-start gap-2">
                          <VerdictMark verdict={x.verdict as Verdict} className="mt-0.5 size-4 text-[11px]" />
                          <span className="min-w-0 flex-1">{x.claim_text}</span>
                          <Link to={`/projects/${project.id}/findings?f=${x.id}&all=1`} className="shrink-0 font-mono text-[11px] text-muted-foreground underline" onClick={onClose}>{x.file}:{x.line}</Link>
                        </div>
                        {x.quotes.slice(0, 2).map((q, i) => (
                          <blockquote key={i} className="quote mt-2 border-l-2 pl-3 text-[13px] text-ink-2">
                            “{cleanQuote(q.text)}” <span className="text-xs text-muted-foreground">{q.timestamp || q.cell || (q.page != null ? t("findings.page", { page: q.page }) : "")}</span>
                          </blockquote>
                        ))}
                        {x.evidence_changed && <p className="mt-2 flex items-center gap-1 text-xs text-partial"><AlertTriangle className="size-3" />{t("folder.changed", { why: x.evidence_changed.why })}</p>}
                      </li>
                    ))}
                  </ul>
                </section>
              ))}
              {!count && <p className="text-sm text-muted-foreground">{t("folder.viewNone")}</p>}
            </>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}

/** Sources → Folder: the attached folders of documents, coverage, documents and precedence. */
export function FolderPanel({ project, report }: { project: Project; report: Report | null }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const run = useRun();
  const configured = !!project.settings.corpus_folders?.length;
  const { data, isLoading } = useQuery({ queryKey: ["corpus", project.id], queryFn: () => api.corpus(project.id), retry: false });
  const [view, setView] = React.useState<string | null>(null);
  const [q, setQ] = React.useState("");
  const startEv = run.events.find((e) => e.type === "start");
  const indexing = run.running && startEv?.kind === "index";
  const idx = [...run.events].reverse().find((e) => e.type === "index");
  const index = useMutation({
    mutationFn: () => api.indexCorpus(project.id),
    onSuccess: () => run.follow(),
    onError: (e: Error) => toast.error(friendlyError(e, t)),
  });
  const setDoc = useMutation({
    mutationFn: ({ ref, changes }: { ref: string; changes: Record<string, unknown> }) => api.setDocument(project.id, ref, changes),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["corpus", project.id] }); toast.success(t("folder.savedDoc")); },
    onError: (e: Error) => toast.error(friendlyError(e, t)),
  });
  const setMatch = useMutation({
    mutationFn: ({ key, doc }: { key: string; doc: string | null }) => api.setMatch(project.id, key, doc),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["corpus", project.id] }); toast.success(t("folder.savedMatch")); },
    onError: (e: Error) => toast.error(friendlyError(e, t)),
  });
  if (!configured && !data?.folders.length) return null;
  if (isLoading || !data) return <Skeleton className="h-40" />;
  const counts = new Map((report?.corpus?.documents ?? []).map((d) => [d.ref, d]));
  const cov = data.coverage;
  const unreadable = data.folders.flatMap((f) => (f.unreadable ?? []).map((u) => ({ ...u, folder: f.path })));
  const notIndexed = data.folders.some((f) => !f.indexed);
  const docs = data.documents.filter((d) => !q || d.ref.toLowerCase().includes(q.toLowerCase()) || d.title.toLowerCase().includes(q.toLowerCase()));
  return (
    <Card className="p-4" data-testid="folder-panel">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="flex items-center gap-2 font-serif text-[17px] font-semibold"><FolderOpen className="size-4 text-muted-foreground" />{t("folder.title")}</h2>
          <p className="mt-0.5 max-w-2xl text-xs text-muted-foreground">{t("folder.subtitle")}</p>
        </div>
        {indexing ? (
          <div className="flex w-72 flex-col gap-1.5" data-testid="index-progress" aria-live="polite">
            <div className="flex items-center gap-2 text-xs">
              <Loader2 className="size-3.5 animate-spin text-primary" />
              <span className="flex-1 tabular-nums">{idx ? t("folder.indexing", { folder: String(idx.folder), done: idx.done, total: idx.total }) : t("folder.starting")}</span>
              <Button variant="outline" size="sm" className="h-7 px-2 text-xs" onClick={run.cancel}><Square className="size-3" />{t("run.cancel")}</Button>
            </div>
            <Progress value={idx && Number(idx.total) ? (Number(idx.done) / Number(idx.total)) * 100 : 0} indeterminate={!(idx && Number(idx.total))} data-testid="index-bar" />
          </div>
        ) : (
          <Button variant="outline" size="sm" onClick={() => index.mutate()} disabled={run.running || index.isPending} data-testid="index-folders">
            <RefreshCw />{notIndexed ? t("folder.index") : t("folder.reindex")}
          </Button>
        )}
      </div>
      {data.error && <p className="mt-3 text-sm text-destructive">{data.error}</p>}
      <ul className="mt-3 space-y-1.5 text-sm">
        {data.folders.map((f) => (
          <li key={f.path} className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <span className="font-mono">{f.path}</span>
            {f.privacy && <Badge variant="outline" className={cn(f.privacy === "confidential" && "border-partial/50 text-partial")}><ShieldCheck className="size-3" />{t(`folder.privacyNames.${f.privacy}`)}</Badge>}
            {f.indexed ? (
              <span className="text-xs text-muted-foreground">{t("folder.counts", { documents: f.documents ?? 0, files: f.files ?? 0 })}</span>
            ) : <span className="text-xs text-partial">{t("folder.notIndexed")}</span>}
            {f.index && <span className="w-full text-[11px] text-muted-foreground" data-testid="index-location">{t("folder.location", { path: f.index })}</span>}
          </li>
        ))}
      </ul>
      {!!cov.documents && (
        <p className={cn("mt-3 rounded-md px-3 py-2 text-sm", cov.unreadable_documents ? "bg-partial/10 text-partial" : "bg-well text-ink-2")} data-testid="folder-coverage">
          {cov.unreadable_documents
            ? t("folder.coverageWarning", { bad: cov.unreadable_documents, total: cov.documents })
            : t("folder.coverageOk", { total: cov.documents })}
        </p>
      )}
      {(data.privacy_notice ?? []).map((n, i) => <p key={i} className="mt-2 flex items-start gap-1.5 text-xs text-partial"><AlertTriangle className="mt-0.5 size-3 shrink-0" />{n}</p>)}
      {data.privacy_error && <p className="mt-2 flex items-start gap-1.5 text-xs text-destructive"><AlertTriangle className="mt-0.5 size-3 shrink-0" />{data.privacy_error}</p>}
      {data.ties.length > 0 && (
        <div className="mt-3 space-y-2 rounded-md border p-3" data-testid="folder-ties">
          <p className="text-sm font-medium">{t("folder.ties")}</p>
          {data.ties.map((tie) => (
            <div key={tie.key} className="flex flex-wrap items-center gap-2 text-sm">
              <span className="font-mono text-xs">{tie.key}</span>
              <div className="w-80"><Select ariaLabel={tie.key} value="__none" onValueChange={(v) => v !== "__none" && setMatch.mutate({ key: tie.key, doc: v })}
                options={[{ value: "__none", label: t("folder.choose") }, ...tie.candidates.map((c) => ({ value: c, label: c }))]} /></div>
            </div>
          ))}
        </div>
      )}
      {data.documents.length > 0 && (
        <>
          <div className="mt-4 flex items-center justify-between gap-3">
            <h3 className="text-[11px] font-semibold tracking-[0.06em] text-muted-foreground uppercase">{t("folder.documents")} · {data.documents.length}</h3>
            {data.documents.length > 8 && <Input className="h-8 max-w-xs" placeholder={t("folder.filter")} aria-label={t("folder.filter")} value={q} onChange={(e) => setQ(e.target.value)} />}
          </div>
          <div className="mt-2 max-h-[420px] overflow-auto scrollbar-thin">
            <table className="w-full text-sm" data-testid="folder-documents">
              <thead className="sticky top-0 border-b bg-card text-left text-[11px] font-semibold tracking-[0.06em] uppercase text-muted-foreground">
                <tr>
                  <th className="py-2 pr-3 font-medium">{t("folder.document")}</th>
                  <th className="py-2 pr-3 font-medium">{t("folder.date")}</th>
                  <th className="py-2 pr-3 font-medium">{t("folder.precedence")}</th>
                  <th className="hidden py-2 pr-3 font-medium md:table-cell">{t("folder.checks")}</th>
                  <th className="py-2 text-right font-medium"><span className="sr-only">{t("folder.actions")}</span></th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {docs.map((d) => {
                  const c = counts.get(d.ref);
                  return (
                    <tr key={d.ref} className={cn(!d.used && "text-muted-foreground")} data-testid={`doc-${d.ref}`}>
                      <td className="max-w-[340px] py-2 pr-3">
                        <div className="truncate font-mono text-xs" title={d.ref}>{d.path}</div>
                        {d.title && <div className="truncate text-xs text-muted-foreground">{d.title}</div>}
                        {d.superseded_by && <div className="truncate text-[11px] text-muted-foreground">{t("folder.supersededBy", { ref: d.superseded_by })}</div>}
                      </td>
                      <td className="py-2 pr-3"><DateField d={d} onSave={(v) => setDoc.mutate({ ref: d.ref, changes: { date: v } })} /></td>
                      <td className="py-2 pr-3"><DocStatus d={d} /></td>
                      <td className="hidden py-2 pr-3 text-xs tabular-nums md:table-cell">
                        {c ? t("folder.checkCounts", { supports: c.supports ?? 0, partial: c.partial ?? 0, contradicts: c.contradicts ?? 0 }) : "—"}
                      </td>
                      <td className="py-2 text-right whitespace-nowrap">
                        <Button variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={() => setDoc.mutate({ ref: d.ref, changes: { authoritative: d.authoritative ? null : true } })}>
                          {d.authoritative ? t("folder.notAuthoritative") : t("folder.makeAuthoritative")}
                        </Button>
                        <Button variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={() => setDoc.mutate({ ref: d.ref, changes: { exclude: d.exclude ? null : true } })}>
                          {d.exclude ? t("folder.include") : t("folder.exclude")}
                        </Button>
                        <Button variant="ghost" size="icon-sm" onClick={() => setView(d.ref)} aria-label={`${t("folder.view")} ${d.ref}`} title={t("folder.view")} data-testid={`view-doc-${d.ref}`}><Eye /></Button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </>
      )}
      {unreadable.length > 0 && (
        <details className="mt-3 text-sm" data-testid="folder-unreadable">
          <summary className="cursor-pointer text-muted-foreground">{t("folder.unreadable", { count: unreadable.length })}</summary>
          <ul className="mt-2 space-y-1">
            {unreadable.map((u) => (
              <li key={`${u.folder}/${u.path}`} className="flex flex-wrap gap-x-2 text-xs"><span className="font-mono">{u.folder}/{u.path}</span><span className="text-muted-foreground">{t(`folder.status.${u.status}`, { defaultValue: u.reason || u.status })}</span></li>
            ))}
          </ul>
        </details>
      )}
      <DocumentView project={project} doc={view} onClose={() => setView(null)} />
    </Card>
  );
}
