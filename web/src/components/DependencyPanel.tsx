import * as React from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Check, Plus, Undo2, X } from "lucide-react";
import { api, LINK_KINDS, type ClaimLink, type ClaimRow, type LinkChange, type LinkKind } from "@/lib/api";
import { useReport } from "@/pages/project/hooks";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { VerdictMark } from "@/components/common";

type Edit = { action: "add" | "confirm" | "reject" | "clear"; dependent: string; premise: string; kind?: LinkKind | null; group?: string | null };

/** Saves a link edit, rebuilds the report (no model calls) and offers Undo. */
function useLinkEdit(pid: string) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["report", pid] });
    qc.invalidateQueries({ queryKey: ["graph", pid] });
  };
  const undo = (e: Edit, prev: LinkChange["previous"]) => {
    const back: Edit = !prev ? { ...e, action: "clear" }
      : prev.status === "rejected" ? { ...e, action: "reject" }
      : { ...e, action: "confirm", kind: prev.kind ?? null, group: prev.group ?? null };
    return api.editLink(pid, back).then(() => { refresh(); toast.success(t("links.undone")); }).catch((err: Error) => toast.error(err.message));
  };
  return useMutation({
    mutationFn: (e: Edit) => api.editLink(pid, e),
    onSuccess: (r, e) => {
      refresh();
      if (r.warning) toast.warning(t("links.cycle"));
      toast.success(t(`links.done.${e.action}`), { action: { label: t("verdicts.undo"), onClick: () => undo(e, r.previous) } });
    },
    onError: (err: Error) => toast.error(err.message),
  });
}

function how(l: ClaimLink, t: (k: string, o?: Record<string, unknown>) => string): string {
  if (l.origin === "human") return l.human === "confirmed" ? t("links.how.confirmed") : t("links.how.human");
  if (l.method === "cue") return l.detail.cue ? t("links.how.cueWord", { cue: l.detail.cue }) : l.detail.numbers?.length ? t("links.how.numbers", { numbers: l.detail.numbers.join(", ") }) : t("links.how.cue");
  return t(`links.how.${l.method}`);
}

/** "checked by 2 independent checks" (or what the checks found), with each check's reason. */
function CheckStatus({ link }: { link: ClaimLink }) {
  const { t } = useTranslation();
  const [open, setOpen] = React.useState(false);
  const c = link.checks;
  if (!c || link.kind === "basis") return null;
  const items = c.items ?? [];
  const label = t(`links.checks.${c.outcome}`, { count: items.length });
  const answered = items.filter((x): x is NonNullable<typeof x> => !!x);
  return (
    <div className="text-[11px]" data-testid="link-checks" data-outcome={c.outcome}>
      {answered.length > 0 ? (
        <button type="button" className={cn("cursor-pointer underline decoration-dotted underline-offset-2", c.outcome === "verified" ? "text-ink-2" : "text-muted-foreground")}
          aria-expanded={open} onClick={() => setOpen((v) => !v)} data-testid="link-checks-toggle">{label}</button>
      ) : <span className="text-muted-foreground">{label}</span>}
      {open && (
        <ol className="mt-1 space-y-0.5 text-muted-foreground" data-testid="link-check-reasons">
          {items.map((x, i) => (
            <li key={i}>
              <span className="font-medium text-ink-2">{t("links.checks.item", { n: i + 1 })}</span>{" "}
              {x ? <>{t(`links.checks.direction.${x.direction}`)}{x.kind ? ` · ${t(`links.kind.${x.kind}`)}` : ""} — {x.reason} <span className="font-mono">({x.model})</span></> : t("links.checks.noAnswer")}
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
  const suggested = link.status === "suggested";
  const rejected = link.status === "rejected";
  const byChecks = rejected && link.origin !== "human";
  const otherKey = side === "premise" ? link.premise : link.dependent;
  return (
    <li data-testid="link-row" data-status={link.status} data-kind={link.kind} data-origin={link.origin} data-other={otherKey}
      className={cn("rounded-md border px-3 py-2", suggested ? "border-dashed border-input bg-transparent" : rejected ? "border-transparent bg-transparent opacity-60" : "border-border bg-card")}>
      <div className="flex items-start gap-2.5">
        {otherRow?.effective_verdict ? <VerdictMark verdict={otherRow.effective_verdict} className="mt-0.5 size-4 text-[11px]" /> : <span aria-hidden className="mt-0.5 inline-block size-4 shrink-0 rounded-sm border border-dashed border-input" />}
        <div className="min-w-0 flex-1 space-y-1">
          <p className={cn("font-serif text-[14px] leading-snug", rejected && "line-through decoration-1")}>{other.text}</p>
          <p className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[11px] text-muted-foreground">
            <Link to={`/projects/${pid}/claims?c=${encodeURIComponent(otherKey)}`} className="font-mono hover:underline">{other.file}:{other.line}</Link>
            <span className="font-medium text-ink-2">{t(`links.kind.${link.kind}`)}{link.group ? ` · ${t("links.group", { group: link.group })}` : ""}</span>
            <span>{suggested ? t("links.suggested") : byChecks ? t("links.rejectedByChecks") : rejected ? t("links.rejected") : t("links.active")} · {how(link, t)}</span>
            {link.carried && <span className="text-partial">{t("links.carried")}</span>}
          </p>
          {link.detail.quote && !rejected && <p className="line-clamp-2 text-[11px] text-ink-2 italic">“{link.detail.quote}”</p>}
          <CheckStatus link={link} />
        </div>
        <div className="flex shrink-0 items-center gap-1">
          {byChecks ? (
            <Button variant="outline" size="icon-sm" aria-label={t("links.confirm")} title={t("links.confirm")} disabled={m.isPending} onClick={() => m.mutate({ action: "confirm", ...pair })} data-testid="link-confirm"><Check /></Button>
          ) : rejected ? (
            <Button variant="ghost" size="sm" className="h-7 px-2 text-xs" disabled={m.isPending} onClick={() => m.mutate({ action: "clear", ...pair })} data-testid="link-clear"><Undo2 className="size-3.5" />{t("links.unreject")}</Button>
          ) : (
            <>
              {link.kind !== "basis" && (
                <div className="w-28"><Select ariaLabel={t("links.kindLabel")} value={link.kind}
                  onValueChange={(v) => m.mutate({ action: "confirm", ...pair, kind: v as LinkKind })}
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
  const premises = links.filter((l) => l.dependent === claimKey && l.status !== "rejected");
  const users = links.filter((l) => l.premise === claimKey && l.status !== "rejected");
  const rejected = links.filter((l) => (l.dependent === claimKey || l.premise === claimKey) && l.status === "rejected");
  const notes = byKey.get(claimKey)?.link_notes ?? [];
  const order = (a: ClaimLink, b: ClaimLink) => (a.status === b.status ? 0 : a.status === "active" ? -1 : 1);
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
