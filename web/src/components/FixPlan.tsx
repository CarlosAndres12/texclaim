import * as React from "react";
import { useTranslation } from "react-i18next";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { ClipboardList, Copy, Download, Loader2, Wand2 } from "lucide-react";
import { api, urls, type FixPlan as FixPlanInfo } from "@/lib/api";
import { formatDate } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Alert, Progress } from "@/components/ui/misc";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";

/** Copy text, also on plain http (no navigator.clipboard outside secure contexts). */
async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch { /* fall through */ }
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  ta.select();
  let ok = false;
  try { ok = document.execCommand("copy"); } catch { ok = false; }
  document.body.removeChild(ta);
  return ok;
}

/** The fix plan: a prompt for an AI agent to fix every open problem (asking the author first,
 * testing rewrites with a blind agent, re-checking with texclaim), written with the problems
 * file into the project folder. */
export function FixPlanPanel({ pid }: { pid: string }) {
  const { t, i18n } = useTranslation();
  const qc = useQueryClient();
  const [open, setOpen] = React.useState(false);
  const [model, setModel] = React.useState("");
  const { data } = useQuery({ queryKey: ["fixplan", pid], queryFn: () => api.fixPlan(pid) });
  const make = useMutation({
    mutationFn: (noModel: boolean) => api.makeFixPlan(pid, noModel ? { no_model: true } : { model: model.trim() || null }),
    onSuccess: (d: FixPlanInfo) => {
      qc.setQueryData(["fixplan", pid], d);
      if (d.draft?.error) toast.warning(t("fixPlan.draftFailed", { model: d.draft.model, error: d.draft.error }), { duration: 10000 });
      else toast.success(t("fixPlan.written", { count: d.counts?.problems ?? 0 }));
      setOpen(true);
    },
    onError: (e: Error) => toast.error(e.message, { duration: 8000 }),
  });
  const copy = async () => {
    if (data?.plan && (await copyText(data.plan))) toast.success(t("fixPlan.copied"));
    else toast.error(t("fixPlan.copyFailed"));
  };
  const defaultModel = data?.default_model || "cli:claude/opus";
  const c = data?.counts;

  return (
    <section className="space-y-3 border-t pt-6" data-testid="fix-plan">
      <h3 className="flex items-center gap-2 font-serif text-[17px] font-semibold"><ClipboardList className="size-4 text-muted-foreground" />{t("fixPlan.title")}</h3>
      <p className="text-xs leading-relaxed text-muted-foreground">{t("fixPlan.hint")}</p>
      <div className="space-y-1.5">
        <label htmlFor="fix-model" className="text-xs text-muted-foreground">{t("fixPlan.model")}</label>
        <Input id="fix-model" className="h-8 font-mono text-xs" placeholder={defaultModel} value={model} onChange={(e) => setModel(e.target.value)} disabled={make.isPending} />
      </div>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" onClick={() => make.mutate(false)} disabled={make.isPending} data-testid="fix-plan-make"><Wand2 />{data?.exists ? t("fixPlan.remake") : t("fixPlan.make")}</Button>
        <Button size="sm" variant="outline" onClick={() => make.mutate(true)} disabled={make.isPending} title={t("fixPlan.noModelHint")} data-testid="fix-plan-no-model">{t("fixPlan.noModel")}</Button>
      </div>
      {make.isPending && (
        <div className="space-y-1.5" data-testid="fix-plan-busy">
          <Progress indeterminate />
          <p className="flex items-center gap-1.5 text-xs text-muted-foreground"><Loader2 className="size-3 animate-spin" />{make.variables ? t("fixPlan.writingNoModel") : t("fixPlan.writing", { model: model.trim() || defaultModel })}</p>
        </div>
      )}
      {data?.exists && c && !make.isPending && (
        <div className="space-y-2 text-xs text-ink-2">
          <p data-testid="fix-plan-counts">{t("fixPlan.counts", { count: c.problems, high: c.high, medium: c.medium, low: c.low, decisions: c.decisions })}</p>
          <p className="text-muted-foreground">{data.drafted_by ? t("fixPlan.draftedBy", { model: data.drafted_by }) : t("fixPlan.draftedByCode")}{data.generated_at && ` · ${formatDate(data.generated_at, i18n.language)}`}</p>
          {data.outdated && <Alert variant="warning"><p>{t("fixPlan.outdated")}</p></Alert>}
          <div className="flex flex-wrap gap-2">
            <Button size="sm" variant="outline" onClick={() => setOpen(true)} data-testid="fix-plan-open">{t("fixPlan.view")}</Button>
            <Button size="sm" variant="outline" onClick={copy} data-testid="fix-plan-copy"><Copy />{t("fixPlan.copy")}</Button>
          </div>
          <ul>
            <li><a href={urls.fixPlan(pid, "md")} download className="flex items-center gap-2 py-1 hover:text-foreground"><Download className="size-3.5 text-muted-foreground" />texclaim_fix_plan.md</a></li>
            <li><a href={urls.fixPlan(pid, "json")} download className="flex items-center gap-2 py-1 hover:text-foreground"><Download className="size-3.5 text-muted-foreground" />texclaim_fix_problems.json</a></li>
          </ul>
          {data.folder && <p className="break-all text-muted-foreground">{t("fixPlan.savedIn")} <span className="font-mono">{data.folder}</span></p>}
        </div>
      )}
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-w-4xl" closeLabel={t("app.close")}>
          <DialogHeader>
            <DialogTitle>{t("fixPlan.title")}</DialogTitle>
            <DialogDescription>{t("fixPlan.dialogHint")}</DialogDescription>
          </DialogHeader>
          <pre className="max-h-[60vh] overflow-auto rounded-md bg-well p-4 font-mono text-xs leading-relaxed whitespace-pre-wrap" data-testid="fix-plan-text">{data?.plan}</pre>
          <div className="flex flex-wrap justify-end gap-2">
            <Button variant="outline" asChild><a href={urls.fixPlan(pid, "json")} download><Download />{t("fixPlan.problemsFile")}</a></Button>
            <Button variant="outline" asChild><a href={urls.fixPlan(pid, "md")} download><Download />{t("fixPlan.planFile")}</a></Button>
            <Button onClick={copy}><Copy />{t("fixPlan.copy")}</Button>
          </div>
        </DialogContent>
      </Dialog>
    </section>
  );
}
