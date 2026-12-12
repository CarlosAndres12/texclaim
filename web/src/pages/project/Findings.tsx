import * as React from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { ChevronLeft, ChevronRight, Copy, ExternalLink, FileSearch, MapPin, Search, SearchX, Sparkles } from "lucide-react";
import { api, shownVerdict, urls, type Project, type Quote, type Report, type ReviewStatus, type QuoteCheck, type TableLookup, type Unit, type Verdict } from "@/lib/api";
import { cleanClaim, cleanQuote, cn, copyText, displayKey, VERDICT_COLOR, VERDICTS } from "@/lib/utils";
import { Card, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Switch } from "@/components/ui/switch";
import { Label } from "@/components/ui/label";
import { Alert, Skeleton } from "@/components/ui/misc";
import { EmptyState, ErrorState, VerdictBadge, VerdictMark } from "@/components/common";
import { PdfViewer } from "@/components/PdfViewer";
import { VerdictPicker } from "@/components/VerdictPicker";
import { DependencyPanel } from "@/components/DependencyPanel";
import { FigureThumb, useFigureName } from "@/components/FigureThumb";
import { Contradictions, DocumentFilter, reportDocuments, useDocumentParam } from "@/components/Documents";
import { isNotFound, useReport } from "./hooks";
import { useLabelName, useVerdictName } from "@/lib/profile";

type Origin = "all" | "cited" | "internal" | "conclusions" | "figures";

function Field({ label, children, tone }: { label: string; children: React.ReactNode; tone?: string }) {
  return (
    <div className="space-y-1">
      <h4 className="text-[11px] font-semibold tracking-[0.06em] text-muted-foreground uppercase">{label}</h4>
      <div className="text-sm leading-relaxed text-ink-2" style={tone ? { color: tone } : undefined}>{children}</div>
    </div>
  );
}

function QuoteCard({ q, active, onShow, canShow, self = false }: { q: Quote; active: boolean; onShow: () => void; canShow: boolean; self?: boolean }) {
  const { t } = useTranslation();
  return (
    <figure className={cn("scroll-mt-20 rounded-md p-3 transition-colors", active ? "bg-well" : "")}>
      <blockquote className="quote text-[15px] leading-relaxed"><span className={cn(active && "mark")}>“{cleanQuote(q.text)}”</span></blockquote>
      <figcaption className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
        {q.doc ? (<>
          <span className="font-mono text-[11px] text-ink-2" data-testid="quote-doc">{q.doc.ref}</span>
          {q.timestamp ? <span>{q.timestamp}</span> : q.cell ? <span>{q.cell}</span>
            : q.page_label && String(q.page_label).startsWith("slide") ? <span>{t("folder.slide", { n: String(q.page_label).split(" ").pop() })}</span>
            : q.page != null && <span>{t("findings.page", { page: q.page })}</span>}
          {q.doc.date && <span>{t("folder.dated", { date: q.doc.date })}</span>}
        </>) : self ? (q.page_label && <span>{q.page_label}</span>) : (<>
          {q.page != null && <span>{t("findings.page", { page: q.page })}{q.page_label && String(q.page_label) !== String(q.page) ? ` (${t("findings.printed", { label: q.page_label })})` : ""}</span>}
          {q.section && <span className="truncate">{q.section}</span>}
        </>)}
        <span>{t("findings.match", { score: q.score })}</span>
        {canShow && <Button variant="link" size="sm" className="h-auto p-0 text-xs" onClick={onShow}><MapPin className="size-3" />{t("findings.showInPdf")}</Button>}
      </figcaption>
    </figure>
  );
}

function TableLookupCard({ tl }: { tl: TableLookup }) {
  const { t } = useTranslation();
  const figs = (tl.figures ?? []).filter((f) => f.cells.length);
  if (!figs.length) return null;
  return (
    <Field label={t("findings.tableLookup")}>
      <ul className="space-y-1.5" data-testid="table-lookup">
        {figs.map((f, i) => (
          <li key={i} className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
            <span className="font-medium text-foreground">{f.text || f.value}</span>
            <span className="text-xs text-muted-foreground">{t(`findings.tableMeasure.${f.measure}`, { defaultValue: f.measure })}</span>
            <span className="text-muted-foreground">→</span>
            {f.cells.map((c, j) => (
              <span key={j} className="inline-flex items-baseline gap-1">
                <span className="font-mono text-[11px] text-ink-2" data-testid="table-cell">{c.cell}</span>
                <span>= {c.value}</span>
                {c.doc?.ref && <span className="font-mono text-[11px] text-muted-foreground">({c.doc.ref})</span>}
              </span>
            ))}
            <span className={cn("text-xs font-medium", f.status === "ok" ? "text-supported" : f.status === "wrong" ? "text-contradicted" : "text-muted-foreground")}>
              {t(`findings.tableStatus.${f.status}`, { defaultValue: f.status })}
            </span>
          </li>
        ))}
      </ul>
    </Field>
  );
}

function QuoteCheckCard({ qs, attribution }: { qs?: QuoteCheck[] | null; attribution?: Unit["attribution"] }) {
  const { t } = useTranslation();
  if (!qs?.length && !attribution) return null;
  const tone = (s: string) => s === "verbatim" ? "text-supported" : s === "wrong_speaker" || s === "not_in_transcript" ? "text-contradicted" : "text-partial";
  return (
    <>
      {attribution && (
        <Field label={t("quotes.attribution")}>
          <p data-testid="attribution-card">“{attribution.phrase}” → <span className="font-medium text-foreground">{attribution.label || attribution.target}</span></p>
        </Field>
      )}
      {!!qs?.length && (
        <Field label={t("quotes.card")}>
          <ul className="space-y-3" data-testid="quote-check">
            {qs.map((q, i) => (
              <li key={i} className="space-y-1">
                <div className="flex flex-wrap items-baseline gap-x-2">
                  <span className="quote">“{q.quote}”</span>
                  <span className="text-xs text-muted-foreground">{t("quotes.attributedTo", { name: q.speaker || "?" })}</span>
                  <span className={cn("text-xs font-medium", tone(q.status))} data-testid="quote-status">{t(`quotes.status.${q.status}`, { defaultValue: q.status })}</span>
                </div>
                {q.name && (
                  <div className="font-mono text-[11px] text-muted-foreground" data-testid="quote-where">
                    {q.name}{q.timestamp ? ` · ${q.timestamp}` : ""}{(q.person || q.label) ? ` · ${t("quotes.saidBy", { name: q.person || q.label })}` : ""}
                  </div>
                )}
                {q.diff_text && <div className="text-xs"><span className="text-muted-foreground">{t("quotes.diff")}: </span><span className="font-mono">{q.diff_text}</span></div>}
                {q.context && <div className="text-xs"><span className="text-muted-foreground">{t("quotes.sentence")}: </span>{q.context}</div>}
                {!!q.excerpt?.length && (
                  <div className="rounded-md bg-well px-3 py-2 text-xs leading-relaxed" data-testid="transcript-excerpt">
                    {q.excerpt.map((l, j) => (
                      <div key={j} className={cn(l.match && "font-medium text-foreground")}>
                        {l.timestamp && <span className="mr-1.5 font-mono text-[11px] text-muted-foreground">[{l.timestamp}]</span>}
                        {(l.person || l.label) && <span className="mr-1">{l.person || l.label}:</span>}
                        <span>{l.text}</span>
                      </div>
                    ))}
                  </div>
                )}
              </li>
            ))}
          </ul>
        </Field>
      )}
    </>
  );
}

const STATUSES: ReviewStatus[] = ["open", "accepted", "dismissed", "fixed"];
const isReviewed = (u: Unit) => !!u.review && u.review.status !== "open";

function ReviewBox({ u, project }: { u: Unit; project: Project }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const status = u.review?.status ?? "open";
  const [note, setNote] = React.useState(u.review?.note ?? "");
  React.useEffect(() => setNote(u.review?.note ?? ""), [u.unit_key, u.review?.note]);
  const m = useMutation({
    mutationFn: (v: { status: ReviewStatus; note: string }) => api.review(project.id, u.id, v.status, v.note),
    onSuccess: (r) => {
      // update the cached report in place so the list does not jump while reviewing
      qc.setQueryData<Report>(["report", project.id], (old) => old && {
        ...old,
        units: old.units.map((x) => x.id === u.id ? { ...x, review: r.review, suppressed: r.review?.status === "dismissed" || x.suppression_source === "pragma" } : x),
      });
      qc.invalidateQueries({ queryKey: ["project", project.id] });
      toast.success(t("findings.review.saved"));
    },
    onError: (e: Error) => toast.error(e.message),
  });
  const [editing, setEditing] = React.useState(false);
  React.useEffect(() => setEditing(false), [u.unit_key]);
  const showNote = editing || !!u.review?.note;
  return (
    <section className="space-y-2" data-testid="review-box" data-status={status}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <span className="text-[11px] font-semibold tracking-[0.06em] text-muted-foreground uppercase">{t("findings.review.title")}</span>
        <div className="inline-flex rounded-md border bg-well p-0.5" role="radiogroup" aria-label={t("findings.review.title")} title={t("findings.review.hint")}>
          {STATUSES.map((s) => (
            <button key={s} role="radio" aria-checked={status === s} data-testid={`review-${s}`} disabled={m.isPending}
              onClick={() => s !== status && m.mutate({ status: s, note })}
              className={cn("rounded-[4px] px-2.5 py-0.5 text-[13px] transition-colors cursor-pointer", status === s ? "bg-card font-medium text-foreground shadow-[inset_0_0_0_1px_var(--input)]" : "text-muted-foreground hover:text-foreground")}>
              {t(`findings.review.${s}`)}
            </button>
          ))}
        </div>
        {!showNote && <Button variant="link" size="sm" className="h-auto p-0 text-xs" onClick={() => setEditing(true)} data-testid="review-add-note">{t("findings.review.addNote")}</Button>}
      </div>
      {showNote && (
        <div className="flex items-start gap-2">
          <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2} maxLength={2000} aria-label={t("findings.review.note")}
            placeholder={t("findings.review.note")} data-testid="review-note" autoFocus={editing && !u.review?.note}
            className="min-h-[44px] flex-1 resize-y rounded-md border border-input bg-well px-3 py-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring/40" />
          <Button variant="outline" size="sm" disabled={m.isPending || note === (u.review?.note ?? "")} onClick={() => m.mutate({ status, note })}>{t("findings.review.save")}</Button>
        </div>
      )}
    </section>
  );
}

/** The claim-scope verdict, read from the report's claims (a unit only carries its own). */
function ClaimVerdict({ pid, claimKey }: { pid: string; claimKey: string }) {
  const { data: report } = useReport(pid);
  const c = report?.claims?.find((x) => x.key === claimKey);
  return <VerdictPicker pid={pid} claimKey={claimKey} current={c?.human} />;
}

function Detail({ u, project, fileKind, index, total, onPrev, onNext }: {
  u: Unit; project: Project; fileKind?: string; index: number; total: number; onPrev: () => void; onNext: () => void;
}) {
  const { t } = useTranslation();
  const verdictName = useVerdictName();
  const labelName = useLabelName();
  const [quoteIdx, setQuoteIdx] = React.useState(0);
  React.useEffect(() => setQuoteIdx(0), [u.unit_key]);
  const isSelf = u.bib_key === "@self";
  const fig = u.figure;
  const figName = useFigureName();
  const keyLabel = fig ? figName(fig) : displayKey(u.bib_key, t("findings.selfSource"));
  const hasPdf = fileKind === "pdf" && !isSelf && !fig;
  const q = u.quotes[quoteIdx];
  const shown = shownVerdict(u);
  const [scope, setScope] = React.useState<"source" | "claim">(isSelf ? "claim" : "source");
  React.useEffect(() => setScope(isSelf ? "claim" : "source"), [u.unit_key, isSelf]);
  const showQuote = (i: number) => {
    setQuoteIdx(i);
    requestAnimationFrame(() => document.querySelector('[data-testid="pdf-viewer"]')?.scrollIntoView({ block: "nearest", behavior: "smooth" }));
  };
  const copy = async (text: string) => { if (await copyText(text)) toast.success(t("findings.copied")); else toast.error(t("app.copyFailed")); };

  return (
    <div className="grid min-h-0 min-w-0 gap-4 2xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]" data-testid="finding-detail">
      <Card className="min-h-0 min-w-0 overflow-hidden">
        <div className="flex items-center justify-between gap-2 border-b px-5 py-3">
          <div className="flex items-center gap-2">
            <VerdictBadge verdict={shown} withHelp className="text-[13px]" />
            {u.verdict_source === "human" && <span className="text-xs text-muted-foreground" data-testid="model-verdict">{t("verdicts.yoursModel", { verdict: verdictName(u.verdict), label: u.human_verdict ? labelName(u.human_verdict.label) : verdictName(shown) })}</span>}
            {u.needs_review && u.verdict_source !== "human" && <Badge variant="outline" className="border-partial/50 text-partial">{t("findings.needsReview")}</Badge>}
            {u.claim_origin === "internal" && <Badge variant="secondary">{u.role ? t(`findings.role.${u.role}`) : t("findings.internal")}</Badge>}
          </div>
          <div className="flex items-center gap-1 text-xs text-muted-foreground">
            <span className="tabular-nums">{index + 1} / {total}</span>
            <Button variant="ghost" size="icon-sm" onClick={onPrev} disabled={index <= 0} aria-label={t("findings.prev")}><ChevronLeft /></Button>
            <Button variant="ghost" size="icon-sm" onClick={onNext} disabled={index >= total - 1} aria-label={t("findings.next")}><ChevronRight /></Button>
          </div>
        </div>
        <CardContent className="max-h-[calc(100vh-280px)] space-y-6 overflow-auto px-6 pt-5 pb-6 scrollbar-thin">
          <div className="margin-note space-y-2" style={{ ["--note" as string]: VERDICT_COLOR[shown] }}>
            <p className="font-serif text-[20px] leading-snug tracking-[-0.005em]">{cleanClaim(u.claim_text)}</p>
            <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
              <Link to={`/projects/${project.id}/document?line=${u.line}&file=${encodeURIComponent(u.file)}`} className="font-mono hover:underline">{u.file}:{u.line}</Link>
              {u.section && <span>{u.section}</span>}
              <span>{t("findings.key")}: <span className="font-mono">{keyLabel}</span></span>
            </p>
          </div>
          {fig && <FigureThumb pid={project.id} fig={fig} />}
          {u.claim_key && (
            <div className="space-y-2">
              {!isSelf && (
                <div className="flex gap-3 text-xs" role="group" aria-label={t("verdicts.scope")}>
                  {(["source", "claim"] as const).map((s) => (
                    <button key={s} onClick={() => setScope(s)} aria-pressed={scope === s} data-testid={`verdict-scope-${s}`}
                      className={cn("cursor-pointer border-b py-0.5", scope === s ? "border-foreground text-foreground" : "border-transparent text-muted-foreground hover:text-foreground")}>
                      {s === "source" ? t("verdicts.onSource") : t("verdicts.onClaim")}
                    </button>
                  ))}
                </div>
              )}
              {scope === "source" && !isSelf ? (
                <VerdictPicker pid={project.id} claimKey={u.claim_key} source={u.bib_key} sourceLabel={keyLabel} current={u.human_verdict} />
              ) : (
                <ClaimVerdict pid={project.id} claimKey={u.claim_key} />
              )}
            </div>
          )}
          <ReviewBox u={u} project={project} />
          {u.what_is_wrong && (
            <div className="space-y-1" data-testid="what-is-wrong">
              <h4 className="text-[11px] font-semibold tracking-[0.06em] uppercase" style={{ color: VERDICT_COLOR[u.verdict] }}>{t("findings.whatIsWrong")}</h4>
              <p className="font-serif text-[16px] leading-snug italic" style={{ color: VERDICT_COLOR[u.verdict] }}>{u.what_is_wrong}</p>
            </div>
          )}
          {u.what_source_says && <Field label={t("findings.whatSourceSays")}>{u.what_source_says}</Field>}
          {u.other_location?.line && (
            <Field label={t("multi.otherDoc")}>
              <Link data-testid="other-location" className="font-mono text-xs hover:underline"
                to={`/projects/${project.id}/document?line=${u.other_location.line}&file=${encodeURIComponent(u.other_location.file)}`}>
                {u.other_location.file}:{u.other_location.line}
              </Link>
            </Field>
          )}
          {u.analysis && <Field label={t("findings.analysis")}>{u.analysis}</Field>}
          {u.suggested_fix && (
            <Field label={t("findings.suggestedFix")}>
              <div className="relative rounded-md border-l-2 border-supported bg-well py-2.5 pr-10 pl-3 font-serif text-[15px] leading-relaxed text-foreground">
                {u.suggested_fix}
                <Button variant="ghost" size="icon-sm" className="absolute top-1.5 right-1.5" onClick={() => copy(u.suggested_fix!)} aria-label={t("findings.copyFix")}><Copy /></Button>
              </div>
            </Field>
          )}
          {u.table_lookup && <TableLookupCard tl={u.table_lookup} />}
          <QuoteCheckCard qs={u.quote_check} attribution={u.attribution} />
          <Field label={t("findings.evidence")}>
            {u.quotes.length ? (
              <div className="-mx-3 space-y-1">
                {u.quotes.map((qq, i) => <QuoteCard key={i} q={qq} self={isSelf} active={i === quoteIdx && hasPdf} canShow={hasPdf} onShow={() => showQuote(i)} />)}
              </div>
            ) : <p className="text-muted-foreground">{t("findings.noQuotes")}</p>}
          </Field>
          {/* what is wrong and the evidence first; what it rests on after (blind usability round) */}
          {u.claim_key && <DependencyPanel pid={project.id} claimKey={u.claim_key} />}
          <dl className="grid grid-cols-2 gap-x-6 gap-y-3 border-t pt-4 text-xs sm:grid-cols-4">
            <div><dt className="text-muted-foreground">{t("findings.confidence")}</dt><dd className="font-medium">{u.confidence ? t(`values.confidence.${u.confidence}`, { defaultValue: u.confidence }) : "—"}</dd></div>
            <div><dt className="text-muted-foreground">{t("findings.scope")}</dt><dd className="font-medium">{t(`values.scope.${u.evidence_scope}`, { defaultValue: u.evidence_scope })}</dd></div>
            {!isSelf && <div><dt className="text-muted-foreground">{t("findings.citationFunction")}</dt><dd className="font-medium">{u.citation_function ? t(`values.citationFunction.${u.citation_function}`, { defaultValue: u.citation_function }) : "—"}</dd></div>}
            {u.reason_code !== "NONE" && <div><dt className="text-muted-foreground">{t("findings.reason")}</dt><dd className="font-medium">{t(`values.reason.${u.reason_code}`, { defaultValue: u.reason_code })}</dd></div>}
            <div><dt className="text-muted-foreground">{t("overview.model")}</dt><dd className="font-medium">{u.model ?? "—"}</dd></div>
          </dl>
          {!isSelf && fileKind && fileKind !== "none" && (
            <Button variant="outline" size="sm" asChild>
              <a href={urls.sourceFile(project.id, u.bib_key)} target="_blank" rel="noreferrer"><ExternalLink />{t("findings.openSource")}</a>
            </Button>
          )}
        </CardContent>
      </Card>
      <div className="h-[calc(100vh-120px)] min-h-[520px] min-w-0 2xl:h-[calc(100vh-230px)]">
        {hasPdf ? (
          <PdfViewer url={urls.sourceFile(project.id, u.bib_key)} page={q?.page ?? 1} quote={q?.text} className="h-full min-h-[520px]" />
        ) : fig ? (
          <Card className="h-full overflow-auto"><CardContent className="space-y-3 pt-5 text-sm" data-testid="figure-pane">
            <p className="text-xs text-muted-foreground">{t("figures.image")}</p>
            <FigureThumb pid={project.id} fig={fig} size="full" />
          </CardContent></Card>
        ) : isSelf ? (
          <Card className="h-full"><CardContent className="space-y-3 pt-5 text-sm">
            <p className="text-muted-foreground">{t("findings.selfSource")}: {u.quotes.length ? "" : t("findings.noQuotes")}</p>
            {u.quotes.map((qq, i) => <blockquote key={i} className="quote text-[15px] leading-relaxed"><span className="mark">“{cleanQuote(qq.text)}”</span></blockquote>)}
          </CardContent></Card>
        ) : (
          <EmptyState icon={<FileSearch />} title={t("sources.kind.none")} body={t("findings.noPdf")} className="h-full"
            action={<Button variant="outline" asChild><Link to={`/projects/${project.id}/sources`}>{t("project.sources")}</Link></Button>} />
        )}
      </div>
    </div>
  );
}

export default function FindingsTab({ project }: { project: Project }) {
  const { t } = useTranslation();
  const verdictName = useVerdictName();
  const labelName = useLabelName();
  const [params, setParams] = useSearchParams();
  const { data: report, isLoading, error, refetch } = useReport(project.id, !!project.summary);
  const { data: sources } = useQuery({ queryKey: ["sources", project.id], queryFn: () => api.sources(project.id), enabled: !!report });
  const [query, setQuery] = React.useState("");
  const [verdicts, setVerdicts] = React.useState<Set<Verdict>>(new Set());
  const [origin, setOrigin] = React.useState<Origin>((params.get("origin") as Origin) || "all");
  const [flaggedOnly, setFlaggedOnly] = React.useState(params.get("all") !== "1");
  const [showDismissed, setShowDismissed] = React.useState(false);
  const [reviewedOnly, setReviewedOnly] = React.useState(params.get("reviewed") === "1");
  const [doc, setDoc] = useDocumentParam();
  const docs = reportDocuments(report);

  const kinds = React.useMemo(() => Object.fromEntries((sources ?? []).map((s) => [s.bib_key, s.file_kind])), [sources]);
  const flaggedIds = React.useMemo(() => new Set((report?.findings ?? []).filter((f) => f.kind === "unit").map((f) => f.id)), [report]);

  // every filter but the verdict chips: the chips count what it keeps
  const scoped = React.useMemo(() => {
    if (!report) return [];
    const q = query.trim().toLowerCase();
    // "Reviewed by you": every finding with a review (dismissed ones too), flagged or not
    return report.units
      .filter((u) => reviewedOnly ? isReviewed(u) : !u.suppressed || (showDismissed && u.review?.status === "dismissed"))
      .filter((u) => reviewedOnly || !flaggedOnly || flaggedIds.has(u.id))
      .filter((u) => !doc || u.document === doc)
      .filter((u) => origin === "all" || (origin === "figures" ? !!u.figure : origin === "cited" ? u.claim_origin !== "internal" && !u.figure : origin === "internal" ? u.claim_origin === "internal" && !u.role && !u.figure : u.claim_origin === "internal" && !!u.role && !u.figure))
      .filter((u) => !q || `${u.claim_text} ${u.bib_key} ${u.file} ${u.section ?? ""}`.toLowerCase().includes(q));
  }, [report, query, origin, flaggedOnly, flaggedIds, showDismissed, reviewedOnly, doc]);
  const reviewedCount = React.useMemo(() => (report?.units ?? []).filter(isReviewed).length, [report]);
  const list = React.useMemo(() => {
    const order = (v: Verdict) => VERDICTS.indexOf(v);
    return scoped
      .filter((u) => !verdicts.size || verdicts.has(shownVerdict(u)))
      .sort((a, b) => order(shownVerdict(a)) - order(shownVerdict(b)) || a.file.localeCompare(b.file) || a.line - b.line);
  }, [scoped, verdicts]);
  const isNew = React.useMemo(() => new Set(report?.changes?.new ?? []), [report]);

  const selectedId = params.get("f");
  // a finding that leaves the list (dismissed) hands the selection to the one after it
  const lastIdx = React.useRef(0);
  const found = list.findIndex((u) => u.id === selectedId);
  const idx = found >= 0 ? found : Math.min(lastIdx.current, Math.max(0, list.length - 1));
  lastIdx.current = idx;
  const selected = list[idx];
  const select = (id: string) => setParams((p) => { p.set("f", id); return p; }, { replace: true });

  React.useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement)?.tagName === "INPUT") return;
      if (e.key === "j" || e.key === "ArrowDown") { if (list[idx + 1]) { e.preventDefault(); select(list[idx + 1].id); } }
      if (e.key === "k" || e.key === "ArrowUp") { if (list[idx - 1]) { e.preventDefault(); select(list[idx - 1].id); } }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  if (isLoading) return <div className="grid gap-4 lg:grid-cols-[400px_1fr]"><Skeleton className="h-[600px]" /><Skeleton className="h-[600px]" /></div>;
  if (isNotFound(error) || !report) return error && !isNotFound(error) ? <ErrorState error={error} onRetry={() => refetch()} /> : <EmptyState icon={<FileSearch />} title={t("project.notChecked")} body={t("project.startFirst")} />;

  const counts: Partial<Record<Verdict, number>> = {};
  // the chips count what the other filters keep (tab, flagged, dismissed, document, search)
  for (const u of scoped) counts[shownVerdict(u)] = (counts[shownVerdict(u)] ?? 0) + 1;
  const toggle = (v: Verdict) => setVerdicts((s) => { const n = new Set(s); if (n.has(v)) n.delete(v); else n.add(v); return n; });

  return (
    <div className="space-y-4">
    <Contradictions pid={project.id} findings={report.findings} doc={doc} />
    <div className="grid gap-4 lg:grid-cols-[minmax(300px,380px)_minmax(0,1fr)]">
      <Card className="flex min-h-0 flex-col lg:h-[calc(100vh-230px)]">
        <div className="space-y-3 border-b p-4">
          <div className="relative">
            <Search className="absolute top-2.5 left-3 size-4 text-muted-foreground" />
            <Input placeholder={t("findings.search")} value={query} onChange={(e) => setQuery(e.target.value)} className="pl-9" aria-label={t("findings.search")} data-testid="findings-search" />
          </div>
          <DocumentFilter docs={docs} value={doc} onChange={setDoc} />
          <div className="flex flex-wrap gap-x-3.5 gap-y-1 border-b" role="group" aria-label={t("findings.origin")}>
            {(["all", "cited", "internal", "conclusions", ...(report.units.some((u) => u.figure) ? ["figures"] : [])] as Origin[]).map((o) => (
              <button key={o} onClick={() => setOrigin(o)} aria-pressed={origin === o} data-testid={`origin-${o}`}
                className={cn("-mb-px border-b-2 py-1.5 text-[13px] font-medium whitespace-nowrap transition-colors cursor-pointer", origin === o ? "border-foreground text-foreground" : "border-transparent text-muted-foreground hover:text-foreground")}>
                {o === "all" ? t("app.all") : t(`findings.${o}`)}
              </button>
            ))}
          </div>
          <div className="flex flex-wrap gap-1.5" role="group" aria-label={t("findings.verdict")}>
            {VERDICTS.map((v) => (
              <button key={v} onClick={() => toggle(v)} aria-pressed={verdicts.has(v)} disabled={!counts[v] && !verdicts.has(v)}
                className={cn("flex items-center gap-1.5 rounded-sm py-0.5 pr-2 pl-0.5 text-xs transition-colors disabled:opacity-40 cursor-pointer", verdicts.has(v) ? "bg-accent font-semibold text-foreground shadow-[inset_0_0_0_1px_var(--input)]" : "text-ink-2 hover:bg-accent/70")}>
                <VerdictMark verdict={v} className="size-4 text-[11px]" />{verdictName(v)}<span className="tabular-nums text-muted-foreground">{counts[v] ?? 0}</span>
              </button>
            ))}
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
              <Label className="text-xs font-normal text-muted-foreground"><Switch checked={flaggedOnly && !reviewedOnly} onCheckedChange={setFlaggedOnly} disabled={reviewedOnly} data-testid="flagged-only" />{t("findings.flagged")}</Label>
              <Label className="text-xs font-normal text-muted-foreground"><Switch checked={showDismissed || reviewedOnly} onCheckedChange={setShowDismissed} disabled={reviewedOnly} data-testid="show-dismissed" />{t("findings.showDismissed")}</Label>
              <Label className="text-xs font-normal text-muted-foreground" title={t("findings.reviewedHint")}><Switch checked={reviewedOnly} onCheckedChange={(v) => { setReviewedOnly(v); setParams((p) => { if (v) p.set("reviewed", "1"); else p.delete("reviewed"); return p; }, { replace: true }); }} data-testid="reviewed-only" />{t("findings.reviewed")}<span className="tabular-nums">{reviewedCount}</span></Label>
            </div>
            <span className="text-xs text-muted-foreground tabular-nums">{t("findings.count", { count: list.length })}</span>
          </div>
        </div>
        <ul className="min-h-0 flex-1 divide-y overflow-auto scrollbar-thin" data-testid="findings-list" aria-label={t("findings.title")}>
          {list.length === 0 && <li className="flex flex-col items-center gap-2 p-8 text-center text-sm text-muted-foreground"><SearchX className="size-6" />{t("findings.empty")}</li>}
          {list.map((u, i) => (
            <li key={u.unit_key}>
              <button onClick={() => select(u.id)} aria-current={i === idx}
                className={cn("relative w-full px-4 py-3 text-left transition-colors cursor-pointer", i === idx ? "bg-accent" : "hover:bg-accent/50")}>
                {i === idx && <span aria-hidden className="absolute inset-y-0 left-0 w-0.5" style={{ background: VERDICT_COLOR[shownVerdict(u)] }} />}
                <div className="flex items-center gap-2">
                  <VerdictMark verdict={shownVerdict(u)} className="size-4 text-[11px]" />
                  <span className="text-xs font-semibold" style={{ color: VERDICT_COLOR[shownVerdict(u)] }}>{verdictName(shownVerdict(u))}</span>
                  {u.verdict_source === "human" && <span className="rounded-sm bg-well px-1.5 text-[11px] text-ink-2" data-testid="yours-chip">{u.human_verdict ? t("verdicts.yoursLabel", { label: labelName(u.human_verdict.label) }) : t("verdicts.yours")}</span>}
                  {u.claim_origin === "internal" && <Sparkles className="size-3 text-muted-foreground" aria-label={t("findings.internal")} />}
                  {isNew.has(u.id) && <span className="text-[11px] font-medium text-pencil" title={t("findings.review.isNew")}>●</span>}
                  {u.review && u.review.status !== "open" && <span className="rounded-sm bg-well px-1.5 text-[11px] text-ink-2" data-testid="review-chip">{t(`findings.review.${u.review.status}`)}</span>}
                  <span className="ml-auto truncate font-mono text-[11px] text-muted-foreground">{u.figure ? (u.figure.number ? t("figures.name", { n: u.figure.number }) : t("figures.unnamed")) : displayKey(u.bib_key, t("findings.selfSource"))}</span>
                </div>
                <p className="mt-1.5 line-clamp-2 font-serif text-[15px] leading-snug">{cleanClaim(u.claim_text)}</p>
                <p className="mt-0.5 font-mono text-[11px] text-muted-foreground">{u.file}:{u.line}</p>
              </button>
            </li>
          ))}
        </ul>
      </Card>
      {selected ? (
        <Detail u={selected} project={project} fileKind={kinds[selected.bib_key]} index={idx} total={list.length}
          onPrev={() => list[idx - 1] && select(list[idx - 1].id)} onNext={() => list[idx + 1] && select(list[idx + 1].id)} />
      ) : (
        <Alert variant="info"><FileSearch /><p>{t("findings.noSelection")}</p></Alert>
      )}
    </div>
    </div>
  );
}
