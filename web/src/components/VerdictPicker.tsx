import * as React from "react";
import { useTranslation } from "react-i18next";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Check } from "lucide-react";
import { api, LABEL_VERDICT, VERDICT_LABELS, type CascadePreview, type HumanVerdict, type MayRest, type VerdictLabel } from "@/lib/api";
import { cn, VERDICT_COLOR } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { useLinkEdit } from "@/components/DependencyPanel";
import { shownLabels, useLabelName, useProfile } from "@/lib/profile";

/** Verdicts that pass a failure on: only these list what "may rest on this". */
const FAILING: VerdictLabel[] = ["false", "partly", "not-supported"];

/** Statements linked by a suggested link (or one the checks did not confirm): not affected until
 * the person confirms the link. In the preview only the count; after saving, Review lists them
 * with Confirm (no model calls). */
function MayRestOn({ pid, items, interactive }: { pid: string; items: MayRest[]; interactive?: boolean }) {
  const { t } = useTranslation();
  const [open, setOpen] = React.useState(false);
  const [done, setDone] = React.useState<Set<string>>(new Set());
  const m = useLinkEdit(pid);
  if (!items.length) return null;
  const left = items.filter((x) => !done.has(x.key));
  return (
    <div className="space-y-1.5" data-testid="may-rest" data-count={items.length}>
      <p className="text-xs text-ink-2">
        {t("cascade.mayRest", { count: items.length })}
        {interactive ? (
          <Button variant="link" size="sm" className="ml-1 h-auto p-0 text-xs" aria-expanded={open} onClick={() => setOpen((v) => !v)} data-testid="may-rest-review">{t("cascade.mayRestReview")}</Button>
        ) : ` ${t("cascade.mayRestReview")}`}
      </p>
      {interactive && open && (
        <ul className="space-y-1" data-testid="may-rest-list">
          {items.map((x) => (
            <li key={x.key} className="flex items-start gap-2 rounded-md border border-dashed border-input px-2.5 py-1.5" data-testid="may-rest-item" data-key={x.key}>
              <span className="mt-0.5 shrink-0 font-mono text-[11px] text-muted-foreground">{x.label}</span>
              <span className="min-w-0 flex-1">
                <span className="block font-serif text-[13px] leading-snug">{x.text}</span>
                <span className="text-[11px] text-muted-foreground">
                  {t(`links.kindSide.dependent.${x.kind}`)} · {x.status === "rejected" ? t("links.checks.rejected") : t("links.suggested")}
                </span>
              </span>
              {done.has(x.key) ? (
                <span className="shrink-0 text-[11px] text-supported" data-testid="may-rest-confirmed">{t("links.done.confirm")}</span>
              ) : (
                <Button variant="outline" size="sm" className="h-7 shrink-0 px-2 text-xs" disabled={m.isPending} data-testid="may-rest-confirm"
                  onClick={() => m.mutate({ action: "confirm", dependent: x.key, premise: x.premise }, { onSuccess: () => setDone((d) => new Set(d).add(x.key)) })}>
                  <Check className="size-3.5" />{t("links.confirm")}
                </Button>
              )}
            </li>
          ))}
          {left.length === 0 && <li className="text-[11px] text-muted-foreground">{t("cascade.mayRestDone")}</li>}
        </ul>
      )}
    </div>
  );
}

/** Your own verdict on a claim (or on one of its sources). Saved at once, rebuilds the report
 * without model calls, and offers Undo. */
export function VerdictPicker({ pid, claimKey, source, current, sourceLabel, className }: {
  pid: string;
  claimKey: string;
  /** set: the verdict is about this cited source (source scope); unset: about the statement */
  source?: string | null;
  current: HumanVerdict | null | undefined;
  sourceLabel?: string;
  className?: string;
}) {
  const { t } = useTranslation();
  const labelName = useLabelName();
  const profile = useProfile();
  const qc = useQueryClient();
  const [note, setNote] = React.useState(current?.note ?? "");
  const [editing, setEditing] = React.useState(false);
  // what-if: the label under the pointer (or keyboard focus), previewed before saving
  const [hover, setHover] = React.useState<VerdictLabel | "clear" | null>(null);
  const preview = useQuery({
    queryKey: ["cascade-preview", pid, claimKey, source ?? null, hover],
    queryFn: () => api.previewVerdict(pid, { claim: claimKey, source: source ?? null, label: hover! }),
    enabled: !!hover && hover !== current?.label,
    staleTime: 15_000,
    retry: false,
  });
  // after saving a failing verdict: what it affects and what may rest on it (from the preview)
  const [result, setResult] = React.useState<CascadePreview | null>(null);
  React.useEffect(() => { setNote(current?.note ?? ""); setEditing(false); }, [claimKey, source, current?.note]);
  React.useEffect(() => { setResult(null); }, [claimKey, source]);
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["report", pid] });
    qc.invalidateQueries({ queryKey: ["project", pid] });
    qc.invalidateQueries({ queryKey: ["cascade-preview", pid] });
    qc.invalidateQueries({ queryKey: ["recheck", pid] });
  };
  // a plain promise, not a mutation hook: the picker may be gone (the finding left the list)
  const undo = (prev: { label: VerdictLabel | "clear"; note?: string; evidence?: unknown }) =>
    api.setVerdict(pid, { claim: claimKey, source: source ?? null, ...prev })
      .then(() => { refresh(); toast.success(t("verdicts.undone")); })
      .catch((e: Error) => toast.error(e.message));
  const m = useMutation({
    mutationFn: async (v: { label: VerdictLabel | "clear"; note: string }) => {
      // the preview of a failing verdict is kept as its result (no model calls)
      const pv = !source && v.label !== "clear" && FAILING.includes(v.label) && v.label !== current?.label
        ? await api.previewVerdict(pid, { claim: claimKey, source: null, label: v.label }).catch(() => null)
        : undefined;
      const r = await api.setVerdict(pid, { claim: claimKey, source: source ?? null, label: v.label, note: v.note, evidence: current?.evidence ?? undefined });
      return { ...r, pv };
    },
    onSuccess: (r) => {
      refresh();
      setHover(null);
      if (r.pv !== undefined) setResult(r.pv);
      else if (!r.record || !FAILING.includes(r.record.label as VerdictLabel)) setResult(null);
      if (r.started) toast.message(t("cascade.autoStarted"));
      const prev = r.previous;
      toast.success(r.record ? t("verdicts.saved") : t("verdicts.cleared"), {
        duration: 8000,
        action: {
          label: t("verdicts.undo"),
          onClick: () => undo(prev ?{ label: prev.label, note: prev.note ?? "", evidence: prev.evidence } : { label: "clear" }),
        },
      });
    },
    onError: (e: Error) => toast.error(e.message),
  });
  const active = current?.label;
  const showNote = editing || !!current?.note;
  return (
    <section className={cn("space-y-2", className)} data-testid="verdict-picker" data-label={active ?? ""} data-scope={source ? "source" : "claim"}>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <span className="text-[11px] font-semibold tracking-[0.06em] text-muted-foreground uppercase">
          {source ? t("verdicts.titleSource", { source: sourceLabel ?? source }) : t("verdicts.title")}
        </span>
        <div className="inline-flex flex-wrap rounded-md border bg-well p-0.5" role="radiogroup" aria-label={t("verdicts.title")} title={t(source ? "verdicts.hintSource" : "verdicts.hint")}>
          {shownLabels(VERDICT_LABELS, profile).map((l) => {
            const on = active === l;
            const color = VERDICT_COLOR[LABEL_VERDICT[l]];
            return (
              <button key={l} role="radio" aria-checked={on} data-testid={`verdict-${l}`} disabled={m.isPending}
                onClick={() => !on && m.mutate({ label: l, note })}
                onMouseEnter={() => setHover(l)} onMouseLeave={() => setHover(null)}
                onFocus={() => setHover(l)} onBlur={() => setHover(null)}
                className={cn("rounded-[4px] px-2.5 py-0.5 text-[13px] transition-colors cursor-pointer", on ? "bg-card font-semibold shadow-[inset_0_0_0_1px_var(--input)]" : "text-muted-foreground hover:text-foreground")}
                style={on ? { color } : undefined}>
                {labelName(l)}
              </button>
            );
          })}
        </div>
        {active && <Button variant="link" size="sm" className="h-auto p-0 text-xs" disabled={m.isPending} onClick={() => m.mutate({ label: "clear", note: "" })} data-testid="verdict-clear"
          onMouseEnter={() => setHover("clear")} onMouseLeave={() => setHover(null)} onFocus={() => setHover("clear")} onBlur={() => setHover(null)}>{t("verdicts.clear")}</Button>}
        {active && !showNote && <Button variant="link" size="sm" className="h-auto p-0 text-xs" onClick={() => setEditing(true)} data-testid="verdict-add-note">{t("findings.review.addNote")}</Button>}
      </div>
      {hover && hover !== active && preview.data && (
        <p className="text-xs text-ink-2" data-testid="verdict-preview" data-count={preview.data.count} aria-live="polite">
          {preview.data.count
            ? t("cascade.willAffect", { count: preview.data.count, label: labelName(hover) })
            : t("cascade.affectsNone")}
          {preview.data.affected.slice(0, 4).map((a) => (
            <span key={a.key} className="ml-2 font-mono text-[11px] text-muted-foreground">{a.label}</span>
          ))}
          {preview.data.affected.length > 4 && <span className="ml-1 text-muted-foreground">…</span>}
        </p>
      )}
      {hover && hover !== active && preview.data?.may_rest?.length ? <MayRestOn pid={pid} items={preview.data.may_rest} /> : null}
      {!(hover && hover !== active) && result && active && FAILING.includes(active) && (
        <div className="space-y-1.5 rounded-md border border-dashed px-3 py-2" data-testid="verdict-result" data-count={result.count}>
          <p className="text-xs text-ink-2">
            {result.count ? t("cascade.willAffect", { count: result.count }) : t("cascade.affectsNone")}
            {result.affected.slice(0, 4).map((a) => <span key={a.key} className="ml-2 font-mono text-[11px] text-muted-foreground">{a.label}</span>)}
          </p>
          <MayRestOn pid={pid} items={result.may_rest ?? []} interactive />
        </div>
      )}
      {current?.carried && (
        <p className="text-xs text-partial" data-testid="verdict-carried">{t("verdicts.carriedHint", { old: current.carried.old_text })}</p>
      )}
      {active && showNote && (
        <div className="flex items-start gap-2">
          <textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2} maxLength={2000} aria-label={t("verdicts.note")}
            placeholder={t("verdicts.note")} data-testid="verdict-note" autoFocus={editing && !current?.note}
            className="min-h-[44px] flex-1 resize-y rounded-md border border-input bg-well px-3 py-2 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring/40" />
          <Button variant="outline" size="sm" disabled={m.isPending || note === (current?.note ?? "")} onClick={() => active && m.mutate({ label: active, note })}>{t("findings.review.save")}</Button>
        </div>
      )}
      {current?.by && <p className="text-xs text-muted-foreground">{t("verdicts.by", { name: current.by })}</p>}
    </section>
  );
}
