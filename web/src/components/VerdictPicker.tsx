import * as React from "react";
import { useTranslation } from "react-i18next";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { api, LABEL_VERDICT, VERDICT_LABELS, type HumanVerdict, type VerdictLabel } from "@/lib/api";
import { cn, VERDICT_COLOR } from "@/lib/utils";
import { Button } from "@/components/ui/button";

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
  React.useEffect(() => { setNote(current?.note ?? ""); setEditing(false); }, [claimKey, source, current?.note]);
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
    mutationFn: (v: { label: VerdictLabel | "clear"; note: string }) =>
      api.setVerdict(pid, { claim: claimKey, source: source ?? null, label: v.label, note: v.note, evidence: current?.evidence ?? undefined }),
    onSuccess: (r) => {
      refresh();
      setHover(null);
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
          {VERDICT_LABELS.map((l) => {
            const on = active === l;
            const color = VERDICT_COLOR[LABEL_VERDICT[l]];
            return (
              <button key={l} role="radio" aria-checked={on} data-testid={`verdict-${l}`} disabled={m.isPending}
                onClick={() => !on && m.mutate({ label: l, note })}
                onMouseEnter={() => setHover(l)} onMouseLeave={() => setHover(null)}
                onFocus={() => setHover(l)} onBlur={() => setHover(null)}
                className={cn("rounded-[4px] px-2.5 py-0.5 text-[13px] transition-colors cursor-pointer", on ? "bg-card font-semibold shadow-[inset_0_0_0_1px_var(--input)]" : "text-muted-foreground hover:text-foreground")}
                style={on ? { color } : undefined}>
                {t(`verdicts.label.${l}`)}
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
            ? t("cascade.willAffect", { count: preview.data.count, label: t(`verdicts.label.${hover}`, { defaultValue: t("verdicts.clear") }) })
            : t("cascade.affectsNone")}
          {preview.data.affected.slice(0, 4).map((a) => (
            <span key={a.key} className="ml-2 font-mono text-[11px] text-muted-foreground">{a.label}</span>
          ))}
          {preview.data.affected.length > 4 && <span className="ml-1 text-muted-foreground">…</span>}
        </p>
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
