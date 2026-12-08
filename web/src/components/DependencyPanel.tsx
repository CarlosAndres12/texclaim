import * as React from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { ArrowLeftRight, Check, Plus, Undo2, X } from "lucide-react";
import { api, LINK_KINDS, type ClaimLink, type ClaimRow, type LinkAction, type LinkChange, type LinkKind } from "@/lib/api";
import { useReport } from "@/pages/project/hooks";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { VerdictMark } from "@/components/common";

type Edit = { action: LinkAction; dependent: string; premise: string; kind?: LinkKind | null; group?: string | null };

/** Saves a link edit, rebuilds the report (no model calls) and offers Undo. */
export function useLinkEdit(pid: string) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["report", pid] });
    qc.invalidateQueries({ queryKey: ["graph", pid] });
    qc.invalidateQueries({ queryKey: ["cascade-preview", pid] });
    qc.invalidateQueries({ queryKey: ["recheck", pid] });
  };
  const back = (e: Edit, prev: LinkChange["previous"]): Edit =>
    !prev ? { ...e, action: "clear" }
      : prev.status === "rejected" ? { ...e, action: "reject" }
      : prev.status === "kind" ? { ...e, action: "kind", kind: prev.kind ?? null, group: prev.group ?? null }
      : { ...e, action: "confirm", kind: prev.kind ?? null, group: prev.group ?? null };
  const undo = (e: Edit, r: LinkChange) => {
    // Reverse changed two pairs: put each one back
    const steps: Edit[] = e.action === "reverse" && r.previous_all?.length
      ? r.previous_all.map((x) => { const [dependent, premise] = x.target.split(">"); return back({ dependent, premise, action: "clear" }, x.previous); })
      : [back(e, r.previous)];
    return steps.reduce<Promise<unknown>>((p, step) => p.then(() => api.editLink(pid, step)), Promise.resolve())
      .then(() => { refresh(); toast.success(t("links.undone")); }).catch((err: Error) => toast.error(err.message));
  };
  return useMutation({
    mutationFn: (e: Edit) => api.editLink(pid, e),
    onSuccess: (r, e) => {
      refresh();
      if (r.warning) toast.warning(t("links.cycle"));
      toast.success(t(`links.done.${e.action}`), { action: { label: t("verdicts.undo"), onClick: () => undo(e, r) } });
    },
    onError: (err: Error) => toast.error(err.message),
  });
}

type T = (k: string, o?: Record<string, unknown>) => string;

function how(l: ClaimLink, t: T): string {
  if (l.origin === "human") return l.human === "confirmed" ? t("links.how.confirmed") : t("links.how.human");
  const by = l.human === "kind" ? ` · ${t("links.how.kind")}` : "";
  if (l.method === "cue") return (l.detail.cue ? t("links.how.cueWord", { cue: l.detail.cue }) : l.detail.numbers?.length ? t("links.how.numbers", { numbers: l.detail.numbers.join(", ") }) : t("links.how.cue")) + by;
  return t(`links.how.${l.method}`) + by;
}

/** A link the model's checks turned down (status rejected, origin auto): shown with the
 * suggestions, never struck through; only links a person rejected go in the collapsed list. */
const notConfirmed = (l: ClaimLink) => l.status === "rejected" && l.origin !== "human";
const personRejected = (l: ClaimLink) => l.status === "rejected" && l.origin === "human";

/** What the blind checks found, in words, with each check's reason behind a toggle. */
function CheckStatus({ link, side, onReverse, pending }: { link: ClaimLink; side: "premise" | "dependent"; onReverse?: () => void; pending?: boolean }) {
  const { t } = useTranslation();
  const [open, setOpen] = React.useState(false);
  const c = link.checks;
  if (!c || link.kind === "basis") return null;
  const items = c.items ?? [];
  const unmeasured = c.outcome === "verified" && !!c.unmeasured;
  const label = unmeasured ? t("links.checks.unmeasured")
    : c.outcome === "verified" && c.tiebreak ? t("links.checks.tiebreak")
    : t(`links.checks.${c.outcome}`, { count: items.length });
  const answered = items.filter((x): x is NonNullable<typeof x> => !!x);
  const reversible = c.outcome === "reversed" && link.origin !== "human" && !!onReverse;
  return (
    <div className="text-[11px]" data-testid="link-checks" data-outcome={c.outcome} data-unmeasured={unmeasured ? "1" : undefined}>
      {answered.length > 0 ? (
        <button type="button" className={cn("cursor-pointer underline decoration-dotted underline-offset-2", c.outcome === "verified" && !unmeasured ? "text-ink-2" : "text-muted-foreground")}
          aria-expanded={open} onClick={() => setOpen((v) => !v)} data-testid="link-checks-toggle">{label}</button>
      ) : <span className="text-muted-foreground">{label}</span>}
      {c.overstates_premise && c.outcome === "verified" && (
        <span className="ml-2 text-partial" data-testid="link-overstates">{t(`links.overstates.${side}`)}</span>
      )}
      {reversible && (
        <Button variant="link" size="sm" className="ml-2 h-auto p-0 text-[11px]" disabled={pending} onClick={onReverse} data-testid="link-reverse">
          <ArrowLeftRight className="size-3" />{t("links.reverse")}
        </Button>
      )}
      {open && (
        <ol className="mt-1 space-y-0.5 text-muted-foreground" data-testid="link-check-reasons">
          {items.map((x, i) => (
            <li key={i}>
              <span className="font-medium text-ink-2">{x?.tiebreak ? t("links.checks.tiebreakItem") : t("links.checks.item", { n: i + 1 })}</span>{" "}
              {x ? <>{t(`links.checks.direction.${x.direction}`)}{x.kind ? ` · ${t(`links.kindShort.${x.kind}`)}` : ""} — {x.reason} <span className="font-mono">({x.model})</span></> : t("links.checks.noAnswer")}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

function LinkRow({ pid, link, other, otherRow, side }: { pid: string; link: ClaimLink; other: ClaimLink["premise_at"]; otherRow?: ClaimRow; side: "premise" | "dependent" }) {
  const { t } = useTranslation();
  const m = useLinkEdit(pid);
  const pair = { dependent: link.dependent, premise: link.premise };
  const byChecks = notConfirmed(link);
  const rejected = personRejected(link);
  // links the checks did not confirm are shown as suggestions (dashed), never struck through
  const suggested = link.status === "suggested" || byChecks;
  const otherKey = side === "premise" ? link.premise : link.dependent;
  // the kind read from this claim's side: "Based on it" (relies on) / "Based on this" (used by)
  const kindText = t(`links.kindSide.${side}.${link.kind}`);
  const status = link.status === "active" ? t("links.active") : rejected ? t("links.rejected") : t("links.suggested");
  return (
    <li data-testid="link-row" data-status={link.status} data-shown={suggested ? "suggested" : link.status} data-kind={link.kind} data-origin={link.origin} data-other={otherKey}
      data-cross={link.cross_document ? "1" : undefined}
      className={cn("rounded-md border px-3 py-2", suggested ? "border-dashed border-input bg-transparent" : rejected ? "border-transparent bg-transparent opacity-60" : "border-border bg-card")}>
      <div className="flex items-start gap-2.5">
        {otherRow?.effective_verdict ? <VerdictMark verdict={otherRow.effective_verdict} className="mt-0.5 size-4 text-[11px]" /> : <span aria-hidden className="mt-0.5 inline-block size-4 shrink-0 rounded-sm border border-dashed border-input" />}
        <div className="min-w-0 flex-1 space-y-1">
          <p className="font-serif text-[14px] leading-snug">{other.text}</p>
          <p className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[11px] text-muted-foreground">
            <Link to={`/projects/${pid}/claims?c=${encodeURIComponent(otherKey)}`} className="font-mono hover:underline">{other.file}:{other.line}</Link>
            <span className="font-medium text-ink-2" data-testid="link-kind-text">{kindText}{link.group ? ` · ${t("links.group", { group: link.group })}` : ""}</span>
            <span>{status} · {how(link, t)}</span>
            {link.carried && <span className="text-partial">{t("links.carried")}</span>}
            {link.cross_document && <span className="rounded-sm bg-well px-1.5 text-ink-2" data-testid="link-cross">{t("multi.crossBadge")}</span>}
          </p>
          {link.detail.quote && !rejected && <p className="line-clamp-2 text-[11px] text-ink-2 italic">“{link.detail.quote}”</p>}
          <CheckStatus link={link} side={side} pending={m.isPending} onReverse={() => m.mutate({ action: "reverse", ...pair })} />
        </div>
        <div className="flex shrink-0 items-center gap-1">
          {rejected ? (
            <Button variant="ghost" size="sm" className="h-7 px-2 text-xs" disabled={m.isPending} onClick={() => m.mutate({ action: "clear", ...pair })} data-testid="link-clear"><Undo2 className="size-3.5" />{t("links.unreject")}</Button>
          ) : (
            <>
              {link.kind !== "basis" && (
                // on a suggested link the kind changes alone; confirming is a separate action
                <div className="w-28" data-testid="link-kind"><Select ariaLabel={t("links.kindLabel")} value={link.kind}
                  onValueChange={(v) => m.mutate({ action: link.status === "active" ? "confirm" : "kind", ...pair, kind: v as LinkKind })}
                  options={LINK_KINDS.map((k) => ({ value: k, label: t(`links.kindShort.${k}`) }))} /></div>
              )}
              {suggested && <Button variant="outline" size="icon-sm" aria-label={t("links.confirm")} title={t("links.confirm")} disabled={m.isPending} onClick={() => m.mutate({ action: "confirm", ...pair })} data-testid="link-confirm"><Check /></Button>}
              <Button variant="ghost" size="icon-sm" aria-label={t("links.reject")} title={t("links.reject")} disabled={m.isPending} onClick={() => m.mutate({ action: "reject", ...pair })} data-testid="link-reject"><X /></Button>
            </>
          )}
        </div>
      </div>
    </li>
  );
}

function AddPremise({ pid, claimKey, claims, taken }: { pid: string; claimKey: string; claims: ClaimRow[]; taken: Set<string> }) {
  const { t } = useTranslation();
  const [open, setOpen] = React.useState(false);
  const [q, setQ] = React.useState("");
  const [pick, setPick] = React.useState<string | null>(null);
  const [kind, setKind] = React.useState<LinkKind>("derives");
  const m = useLinkEdit(pid);
  const options = React.useMemo(() => {
    const s = q.trim().toLowerCase();
    return claims.filter((c) => c.key !== claimKey && !taken.has(c.key) && (!s || `${c.text} ${c.file}:${c.line}`.toLowerCase().includes(s))).slice(0, 8);
  }, [claims, claimKey, q, taken]);
  if (!open) return <Button variant="link" size="sm" className="h-auto p-0 text-xs" onClick={() => setOpen(true)} data-testid="link-add-open"><Plus className="size-3.5" />{t("links.add")}</Button>;
  const reset = () => { setOpen(false); setQ(""); setPick(null); };
  return (
    <div className="space-y-2 rounded-md border bg-well/60 p-2.5" data-testid="link-add">
      <Input autoFocus value={q} onChange={(e) => { setQ(e.target.value); setPick(null); }} placeholder={t("links.addSearch")} aria-label={t("links.addSearch")} data-testid="link-add-search" className="h-8 text-sm" />
      <ul className="max-h-56 space-y-0.5 overflow-auto scrollbar-thin" role="listbox" aria-label={t("links.addSearch")}>
        {options.map((c) => (
          <li key={c.key}>
            <button role="option" aria-selected={pick === c.key} onClick={() => setPick(c.key)} data-testid="link-add-option" data-key={c.key}
              className={cn("w-full cursor-pointer rounded px-2 py-1 text-left text-[13px]", pick === c.key ? "bg-accent" : "hover:bg-accent/60")}>
              <span className="mr-2 font-mono text-[11px] text-muted-foreground">{c.file}:{c.line}</span><span className="font-serif">{c.text}</span>
            </button>
          </li>
        ))}
        {options.length === 0 && <li className="px-2 py-1 text-xs text-muted-foreground">{t("findings.empty")}</li>}
      </ul>
      <div className="flex flex-wrap items-center gap-2">
        <div className="w-40"><Select ariaLabel={t("links.kindLabel")} value={kind} onValueChange={(v) => setKind(v as LinkKind)} options={LINK_KINDS.map((k) => ({ value: k, label: t(`links.kindShort.${k}`) }))} /></div>
        <Button size="sm" disabled={!pick || m.isPending} data-testid="link-add-submit"
          onClick={() => pick && m.mutate({ action: "add", dependent: claimKey, premise: pick, kind }, { onSuccess: reset })}>{t("links.addSubmit")}</Button>
        <Button size="sm" variant="ghost" onClick={reset}>{t("app.cancel")}</Button>
      </div>
    </div>
  );
}

/** "Relies on / Used by" for one claim: links detected automatically (suggested ones dashed, with
 * confirm and reject) and links you added. No link changes a verdict yet. */
export function DependencyPanel({ pid, claimKey, className }: { pid: string; claimKey: string; className?: string }) {
  const { t } = useTranslation();
  const { data: report } = useReport(pid);
  const [showRejected, setShowRejected] = React.useState(false);
  const links = report?.links ?? [];
  const claims = report?.claims ?? [];
  const byKey = React.useMemo(() => new Map(claims.map((c) => [c.key, c])), [claims]);
  const premises = links.filter((l) => l.dependent === claimKey && !personRejected(l));
  const users = links.filter((l) => l.premise === claimKey && !personRejected(l));
  const rejected = links.filter((l) => (l.dependent === claimKey || l.premise === claimKey) && personRejected(l));
  const notes = byKey.get(claimKey)?.link_notes ?? [];
  // active first, then suggestions, then those the checks did not confirm
  const rank = (l: ClaimLink) => (l.status === "active" ? 0 : l.status === "suggested" ? 1 : 2);
  const order = (a: ClaimLink, b: ClaimLink) => rank(a) - rank(b);
  return (
    <section className={cn("space-y-3", className)} data-testid="dependency-panel">
      <div className="space-y-1.5">
        <h4 className="text-[11px] font-semibold tracking-[0.06em] text-muted-foreground uppercase">{t("links.reliesOn")} <span className="tabular-nums">{premises.length || ""}</span></h4>
        {premises.length > 0 ? (
          <ul className="space-y-1.5" data-testid="relies-on">
            {[...premises].sort(order).map((l) => <LinkRow key={l.id} pid={pid} link={l} other={l.premise_at} otherRow={byKey.get(l.premise)} side="premise" />)}
          </ul>
        ) : <p className="text-xs text-muted-foreground">{t("links.noPremises")}</p>}
        {notes.includes("premise_removed") && <p className="text-xs text-partial">{t("links.premiseRemoved")}</p>}
        <AddPremise pid={pid} claimKey={claimKey} claims={claims} taken={new Set(links.filter((l) => l.dependent === claimKey).map((l) => l.premise))} />
      </div>
      <div className="space-y-1.5">
        <h4 className="text-[11px] font-semibold tracking-[0.06em] text-muted-foreground uppercase">{t("links.usedBy")} <span className="tabular-nums">{users.length || ""}</span></h4>
        {users.length > 0 ? (
          <ul className="space-y-1.5" data-testid="used-by">
            {[...users].sort(order).map((l) => <LinkRow key={l.id} pid={pid} link={l} other={l.dependent_at} otherRow={byKey.get(l.dependent)} side="dependent" />)}
          </ul>
        ) : <p className="text-xs text-muted-foreground">{t("links.noDependents")}</p>}
      </div>
      {rejected.length > 0 && (
        <div className="space-y-1.5">
          <Button variant="link" size="sm" className="h-auto p-0 text-xs text-muted-foreground" onClick={() => setShowRejected((v) => !v)} aria-expanded={showRejected} data-testid="links-rejected-toggle">
            {t("links.rejectedCount", { count: rejected.length })}
          </Button>
          {showRejected && (
            <ul className="space-y-1.5" data-testid="rejected-links">
              {rejected.map((l) => {
                const side = l.dependent === claimKey ? "premise" : "dependent";
                return <LinkRow key={l.id} pid={pid} link={l} other={side === "premise" ? l.premise_at : l.dependent_at} otherRow={byKey.get(side === "premise" ? l.premise : l.dependent)} side={side} />;
              })}
            </ul>
          )}
        </div>
      )}
      <p className="text-[11px] text-muted-foreground">{t("links.hint")}</p>
    </section>
  );
}
