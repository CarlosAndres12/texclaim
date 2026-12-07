import * as React from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Quote as QuoteIcon } from "lucide-react";
import { api, type AttributionItem, type Project, type SpeakerRow } from "@/lib/api";
import { cn } from "@/lib/utils";
import { friendlyError } from "@/lib/errors";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { VerdictMark } from "@/components/common";

const TIE = "text-partial";
const STATUS_TONE: Record<string, string> = {
  tie: TIE, unresolved: "text-muted-foreground", none_by_you: "text-muted-foreground",
  wrong_speaker: "text-contradicted", unmapped: TIE, near: TIE, context: TIE, translated: "text-ink-2",
  verbatim: "text-supported", not_in_transcript: "text-contradicted",
};

function Check({ verdict, reason, unit, pid }: { verdict?: string | null; reason?: string | null; unit?: string | null; pid: string }) {
  const { t } = useTranslation();
  if (!verdict) return <span className="text-muted-foreground">—</span>;
  const body = (
    <span className="inline-flex items-center gap-1.5">
      <VerdictMark verdict={verdict as never} className="size-4 text-[11px]" />
      <span className="text-xs">{t(`verdict.${verdict}`)}{reason && reason !== "NONE" ? ` · ${t(`values.reason.${reason}`, { defaultValue: reason })}` : ""}</span>
    </span>
  );
  return unit ? <Link className="hover:underline" to={`/projects/${pid}/findings?f=${unit}`}>{body}</Link> : body;
}

function TargetSelect({ item, pid, options }: { item: AttributionItem; pid: string; options: { value: string; label: string }[] }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const m = useMutation({
    mutationFn: (target: string | null) => api.setAttribution(pid, item.phrase, target),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["attributions", pid] }); toast.success(t("quotes.savedMap")); },
    onError: (e: Error) => toast.error(friendlyError(e, t)),
  });
  const current = item.status === "none_by_you" ? "none" : item.status === "yours" && item.target ? item.target : "__auto";
  const opts = [
    { value: "__auto", label: item.status === "tie" ? t("quotes.choose") : t("quotes.forget") },
    ...options,
    { value: "none", label: t("quotes.noSource") },
  ];
  if (item.target && !opts.some((o) => o.value === item.target)) opts.splice(1, 0, { value: item.target, label: item.label || item.target });
  return (
    <div className="w-64">
      <Select ariaLabel={`${t("quotes.source")}: ${item.phrase}`} value={current} options={opts}
        onValueChange={(v) => m.mutate(v === "__auto" ? null : v)} />
    </div>
  );
}

function SpeakerName({ row, pid }: { row: SpeakerRow; pid: string }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [v, setV] = React.useState(row.set_by_you ? row.person ?? "" : "");
  React.useEffect(() => setV(row.set_by_you ? row.person ?? "" : ""), [row.person, row.set_by_you]);
  const m = useMutation({
    mutationFn: (name: string | null) => api.setSpeaker(pid, row.transcript, row.label, name),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["attributions", pid] }); toast.success(t("quotes.savedSpeaker")); },
    onError: (e: Error) => toast.error(friendlyError(e, t)),
  });
  return (
    <Input className="h-7 w-44 text-xs" aria-label={`${t("quotes.person")}: ${row.label} (${row.name})`}
      placeholder={row.person && !row.set_by_you ? row.person : t("quotes.namePlaceholder")} value={v}
      onChange={(e) => setV(e.target.value)}
      onBlur={() => { const n = v.trim(); if (n !== (row.set_by_you ? row.person ?? "" : "")) m.mutate(n || null); }}
      onKeyDown={(e) => { if (e.key === "Enter") (e.target as HTMLInputElement).blur(); }} />
  );
}

const TH = "py-2 pr-3 font-medium";

/** Sources → Attributions (phase 28): attributions and the source each names, quotations and where
 * they were said, transcript speakers and their names. */
export function AttributionsPanel({ project }: { project: Project }) {
  const { t } = useTranslation();
  const { data } = useQuery({ queryKey: ["attributions", project.id], queryFn: () => api.attributions(project.id), retry: false });
  if (!data || (!data.items.length && !data.quotes.length && !data.speakers.length)) return null;
  const options = data.targets.map((c) => ({ value: c.target, label: `${c.label}${c.kind === "speaker" ? "" : ` (${c.target.split(":")[0] === "doc" ? c.target.slice(4) : c.kind})`}` }));
  const st = (s: string) => t(`quotes.status.${s}`, { defaultValue: s });
  return (
    <Card className="p-4" data-testid="attributions-panel">
      <h2 className="flex items-center gap-2 font-serif text-[17px] font-semibold"><QuoteIcon className="size-4 text-muted-foreground" />{t("quotes.title")}</h2>
      <p className="mt-0.5 max-w-2xl text-xs text-muted-foreground">{t("quotes.subtitle")}</p>

      <h3 className="mt-4 text-[11px] font-semibold tracking-[0.06em] text-muted-foreground uppercase">{t("quotes.attributions")} · {data.items.length}</h3>
      {data.items.length ? (
        <div className="mt-1 overflow-x-auto">
          <table className="w-full text-sm" data-testid="attributions-table">
            <thead className="border-b text-left text-[11px] font-semibold tracking-[0.06em] uppercase text-muted-foreground">
              <tr><th className={TH}>{t("quotes.line")}</th><th className={TH}>{t("quotes.phrase")}</th><th className={TH}>{t("quotes.source")}</th><th className={TH}>{t("quotes.check")}</th></tr>
            </thead>
            <tbody className="divide-y">
              {data.items.map((a, i) => (
                <tr key={`${a.claim_key}-${i}`} data-testid={`attribution-${i}`}>
                  <td className="py-2 pr-3 align-top font-mono text-xs text-muted-foreground">{a.line}</td>
                  <td className="max-w-[340px] py-2 pr-3 align-top">
                    <div className="font-medium">“{a.phrase}”</div>
                    <div className="line-clamp-2 text-xs text-muted-foreground" title={a.text}>{a.text}</div>
                  </td>
                  <td className="py-2 pr-3 align-top">
                    <div className={cn("text-xs", STATUS_TONE[a.status])} data-testid="attribution-status">
                      {st(a.status)}{a.label && a.status !== "tie" ? `: ${a.label}` : ""}
                    </div>
                    {a.status !== "cited_here" && <div className="mt-1"><TargetSelect item={a} pid={project.id} options={options} /></div>}
                  </td>
                  <td className="py-2 align-top"><Check verdict={a.verdict} reason={a.reason_code} unit={a.unit_id} pid={project.id} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : <p className="mt-1 text-sm text-muted-foreground">{t("quotes.none")}</p>}

      <h3 className="mt-5 text-[11px] font-semibold tracking-[0.06em] text-muted-foreground uppercase">{t("quotes.quotations")} · {data.quotes.length}</h3>
      {data.quotes.length ? (
        <div className="mt-1 overflow-x-auto">
          <table className="w-full text-sm" data-testid="quotes-table">
            <thead className="border-b text-left text-[11px] font-semibold tracking-[0.06em] uppercase text-muted-foreground">
              <tr><th className={TH}>{t("quotes.line")}</th><th className={TH}>{t("quotes.quote")}</th><th className={TH}>{t("quotes.found")}</th><th className={TH}>{t("quotes.where")}</th><th className={TH}>{t("quotes.check")}</th></tr>
            </thead>
            <tbody className="divide-y">
              {data.quotes.map((q, i) => (
                <tr key={`${q.claim_key}-${i}`} data-testid={`quote-row-${i}`}>
                  <td className="py-2 pr-3 align-top font-mono text-xs text-muted-foreground">{q.line}</td>
                  <td className="max-w-[360px] py-2 pr-3 align-top">
                    <div className="quote leading-snug">“{q.quote}”</div>
                    <div className="text-xs text-muted-foreground">{t("quotes.attributedTo", { name: q.speaker || "?" })}</div>
                  </td>
                  <td className={cn("py-2 pr-3 align-top text-xs", STATUS_TONE[q.status])}>{st(q.status)}</td>
                  <td className="py-2 pr-3 align-top text-xs">
                    {q.name ? (<>
                      <div className="font-mono text-[11px]">{q.name}</div>
                      <div className="text-muted-foreground">{q.timestamp}{(q.person || q.label) ? ` · ${t("quotes.saidBy", { name: q.person || q.label })}` : ""}</div>
                    </>) : "—"}
                  </td>
                  <td className="py-2 align-top"><Check verdict={q.verdict} reason={q.reason_code} unit={q.unit_id} pid={project.id} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : <p className="mt-1 text-sm text-muted-foreground">{t("quotes.none")}</p>}

      {data.speakers.length > 0 && (<>
        <h3 className="mt-5 text-[11px] font-semibold tracking-[0.06em] text-muted-foreground uppercase">{t("quotes.speakers")}</h3>
        <div className="mt-1 overflow-x-auto">
          <table className="w-full text-sm" data-testid="speakers-table">
            <thead className="border-b text-left text-[11px] font-semibold tracking-[0.06em] uppercase text-muted-foreground">
              <tr><th className={TH}>{t("quotes.excerpt")}</th><th className={TH}>{t("quotes.label")}</th><th className={TH}>{t("quotes.person")}</th><th className={TH}>{t("quotes.turns")}</th></tr>
            </thead>
            <tbody className="divide-y">
              {data.speakers.map((s) => (
                <tr key={`${s.transcript}|${s.label}`} data-testid={`speaker-${s.label}`}>
                  <td className="py-2 pr-3 font-mono text-[11px]">{s.name}</td>
                  <td className="py-2 pr-3 text-xs">{s.label}</td>
                  <td className="py-2 pr-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <SpeakerName row={s} pid={project.id} />
                      <span className={cn("text-xs", s.person ? "text-muted-foreground" : TIE)}>
                        {s.person ? (s.set_by_you ? t("quotes.setByYou") : s.person) : t("quotes.notMapped")}
                      </span>
                    </div>
                  </td>
                  <td className="py-2 text-xs tabular-nums">{s.turns}{s.first ? ` · ${s.first}` : ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </>)}
      <p className="mt-3 text-xs text-muted-foreground">{t("quotes.rerun")}</p>
    </Card>
  );
}
