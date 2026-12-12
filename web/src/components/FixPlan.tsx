import * as React from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { CheckCircle2, ClipboardList, Copy, Download, History, Loader2, Trash2, Wand2 } from "lucide-react";
import { api, urls, type FixPlan as FixPlanInfo, type FixProblem, type Project } from "@/lib/api";
import { cn, formatDate } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Combobox, type ComboOption } from "@/components/ui/combobox";
import { Alert, Progress } from "@/components/ui/misc";
import { Select } from "@/components/ui/select";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { EmptyState } from "@/components/common";

/** Copy text, also on plain http (no navigator.clipboard outside secure contexts). */
export async function copyText(text: string): Promise<boolean> {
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

function useCopy() {
  const { t } = useTranslation();
  return async (text: string, done?: string) => {
    if (await copyText(text)) toast.success(done ?? t("fixPlan.copied"));
    else toast.error(t("fixPlan.copyFailed"));
  };
}

const AGENT_NAMES: Record<string, string> = { claude: "Claude Code", codex: "Codex", pi: "pi", agy: "Antigravity" };

const quote = (path: string) => (/^[\w@%+=:,./-]+$/.test(path) ? path : `"${path.replace(/(["\\$`])/g, "\\$1")}"`);

/** A shell command with a copy button. */
function Cmd({ cmd, note }: { cmd: string; note?: string }) {
  const { t } = useTranslation();
  const copy = useCopy();
  return (
    <div className="space-y-0.5">
      <div className="flex items-start gap-1 rounded-md bg-well py-1 pr-1 pl-3">
        <code className="min-w-0 flex-1 py-0.5 font-mono text-xs leading-relaxed break-all text-ink-2">{cmd}</code>
        <Button variant="ghost" size="icon-sm" className="shrink-0" onClick={() => copy(cmd, t("fixPlan.cmdCopied"))} aria-label={t("fixPlan.copyCmd")}><Copy /></Button>
      </div>
      {note && <p className="pl-1 text-[11px] text-muted-foreground">{note}</p>}
    </div>
  );
}

const EFFORTS = ["low", "medium", "high", "xhigh", "max"] as const;

function Commands({ folder, model, effort }: { folder: string; model: string; effort: string }) {
  const { t } = useTranslation();
  const plan = '"$(cat texclaim_fix_plan.md)"';
  const steps: { title: string; cmds: { cmd: string; note?: string }[] }[] = [
    { title: t("fixPlan.cmd.open"), cmds: [{ cmd: `cd ${quote(folder)}` }] },
    { title: t("fixPlan.cmd.make"), cmds: [
      { cmd: `texclaim fix-plan .${model ? ` --model ${model}` : ""}${effort ? ` --effort ${effort}` : ""}`, note: t("fixPlan.cmd.makeNote") },
      { cmd: "texclaim fix-plan . --no-model", note: t("fixPlan.cmd.noModelNote") },
    ] },
    { title: t("fixPlan.cmd.agent"), cmds: [
      { cmd: `claude ${plan}`, note: "Claude Code" },
      { cmd: `codex ${plan}`, note: "Codex" },
      { cmd: `pi ${plan}`, note: "pi" },
    ] },
    { title: t("fixPlan.cmd.recheck"), cmds: [
      { cmd: "texclaim check . --dry-run", note: t("fixPlan.cmd.dryNote") },
      { cmd: "texclaim check .", note: t("fixPlan.cmd.checkNote") },
    ] },
    { title: t("fixPlan.cmd.results"), cmds: [
      { cmd: "texclaim show . --finding F-xxxxxxxx", note: t("fixPlan.cmd.showNote") },
      { cmd: "texclaim claims . --flagged", note: t("fixPlan.cmd.claimsNote") },
      { cmd: "texclaim fix-plan .", note: t("fixPlan.cmd.againNote") },
    ] },
    { title: t("fixPlan.cmd.undo"), cmds: [
      { cmd: "texclaim review F-xxxxxxxx open .", note: t("fixPlan.cmd.reviewNote") },
      { cmd: "texclaim verdict K-xxxxxxxx clear .", note: t("fixPlan.cmd.verdictNote") },
    ] },
  ];
  return (
    <Card data-testid="fix-plan-commands">
      <CardHeader><CardTitle>{t("fixPlan.cmd.title")}</CardTitle></CardHeader>
      <CardContent className="space-y-5">
        <p className="text-xs leading-relaxed text-muted-foreground">{t("fixPlan.cmd.hint")}</p>
        <ol className="space-y-4">
          {steps.map((s, i) => (
            <li key={s.title} className="space-y-1.5">
              <h4 className="flex items-baseline gap-2 text-[13px] font-semibold"><span className="font-serif text-pencil tabular-nums">{i + 1}</span>{s.title}</h4>
              {s.cmds.map((c) => <Cmd key={c.cmd} {...c} />)}
            </li>
          ))}
        </ol>
      </CardContent>
    </Card>
  );
}

const SEVERITY_TONE: Record<FixProblem["severity"], string> = {
  high: "bg-destructive/10 text-destructive",
  medium: "bg-amber-500/10 text-amber-700",
  low: "bg-well text-muted-foreground",
};

function ProblemRow({ p, open }: { p: FixProblem; open?: boolean | null }) {
  const { t } = useTranslation();
  const where = p.kind === "bibliography" && p.bib_key ? `[${p.bib_key}]` : `${p.file ?? ""}${p.line ? `:${p.line}` : ""}${p.label ? ` · ${p.label}` : ""}`;
  return (
    <li className="py-2.5">
      <details>
        <summary className="flex cursor-pointer list-none items-baseline gap-2.5 text-sm">
          <span className="w-9 shrink-0 font-mono text-xs text-muted-foreground">{p.id}</span>
          <span className={cn("shrink-0 rounded-sm px-1.5 text-[11px]", SEVERITY_TONE[p.severity])}>{t(`fixPlan.severity.${p.severity}`)}</span>
          <span className="min-w-0 flex-1 truncate font-serif text-ink-2">{p.text ? p.text.replace(/\s+/g, " ") : where}</span>
          {open === false
            ? <span className="flex shrink-0 items-center gap-1 text-[11px] text-supported" data-testid="fix-past-resolved"><CheckCircle2 className="size-3" />{t("fixPlan.history.resolved")}</span>
            : <span className="shrink-0 text-[11px] text-muted-foreground">{p.needs_decision ? t("fixPlan.decide") : t("fixPlan.confirm")}</span>}
        </summary>
        <div className="mt-2 space-y-2 pl-11 text-[13px] leading-relaxed text-ink-2">
          <p className="font-mono text-[11px] text-muted-foreground">{where}</p>
          <p>{p.question.ask}</p>
          <ul className="space-y-1">
            {p.question.options.map((o) => (
              <li key={o.id}>
                <span className="font-semibold">{o.id})</span> {o.label}
                {p.question.recommended === o.id && <span className="ml-1.5 text-[11px] text-supported">{t("fixPlan.recommended")}</span>}
                {o.text && <span className="mt-0.5 block rounded bg-well px-2 py-1 font-mono text-[11px]">{o.text}</span>}
              </li>
            ))}
          </ul>
        </div>
      </details>
    </li>
  );
}

function planWho(t: (k: string, o?: Record<string, unknown>) => string, model: string | null | undefined, effort: string | null | undefined) {
  if (!model) return t("fixPlan.draftedByCode");
  return t("fixPlan.draftedBy", { model: effort ? `${model} · ${t(`fixPlan.efforts.${effort}`)}` : model });
}

/** Past fix plans (kept in .texclaim/fixplans/): when, how many problems, how many are resolved now. */
function FixPlanHistory({ pid, currentId }: { pid: string; currentId?: string | null }) {
  const { t, i18n } = useTranslation();
  const qc = useQueryClient();
  const copy = useCopy();
  const [viewing, setViewing] = React.useState<string | null>(null);
  const { data } = useQuery({ queryKey: ["fixplan-history", pid, currentId], queryFn: () => api.fixPlanHistory(pid) });
  const { data: past, isLoading } = useQuery({
    queryKey: ["fixplan-past", pid, viewing],
    queryFn: () => api.fixPlanPast(pid, viewing!),
    enabled: !!viewing,
  });
  const del = useMutation({
    mutationFn: (hid: string) => api.deleteFixPlanPast(pid, hid),
    onSuccess: () => {
      setViewing(null);
      qc.invalidateQueries({ queryKey: ["fixplan-history", pid] });
      toast.success(t("fixPlan.history.deleted"));
    },
    onError: (e: Error) => toast.error(e.message),
  });
  const plans = data?.plans ?? [];
  if (!plans.length) return null;
  return (
    <Card data-testid="fix-plan-history">
      <CardHeader><CardTitle className="flex items-center gap-2"><History className="size-4 text-muted-foreground" />{t("fixPlan.history.title", { count: plans.length })}</CardTitle></CardHeader>
      <CardContent>
        <p className="mb-3 text-xs leading-relaxed text-muted-foreground">{t("fixPlan.history.hint")}</p>
        <ul className="divide-y">
          {plans.map((h) => {
            const pr = h.progress;
            return (
              <li key={h.id}>
                <button type="button" onClick={() => setViewing(h.id)} className="w-full cursor-pointer space-y-1.5 rounded-sm py-2.5 text-left hover:bg-well/60" data-testid="fix-past-row">
                  <div className="flex items-baseline justify-between gap-2 text-sm">
                    <span className="font-medium">{h.generated_at ? formatDate(h.generated_at, i18n.language) : h.id}</span>
                    {h.current && <span className="rounded-sm bg-primary/10 px-1.5 text-[11px] text-primary">{t("fixPlan.history.current")}</span>}
                  </div>
                  <p className="text-xs text-muted-foreground">
                    {t("fixPlan.history.problems", { count: h.counts?.problems ?? 0 })} · {planWho(t, h.drafted_by, h.effort)}
                  </p>
                  {pr && pr.total > 0 && (
                    <div className="flex items-center gap-2">
                      <Progress value={(100 * pr.resolved) / pr.total} className="h-1.5 flex-1" />
                      <span className="shrink-0 text-[11px] text-muted-foreground tabular-nums" data-testid="fix-past-progress">{t("fixPlan.history.progress", { resolved: pr.resolved, total: pr.total })}</span>
                    </div>
                  )}
                </button>
              </li>
            );
          })}
        </ul>
      </CardContent>
      <Dialog open={!!viewing} onOpenChange={(o) => !o && setViewing(null)}>
        <DialogContent closeLabel={t("app.close")} className="max-h-[90vh] max-w-3xl grid-rows-[auto_minmax(0,1fr)_auto]" data-testid="fix-past-dialog">
          <DialogHeader>
            <DialogTitle>{t("fixPlan.history.planOf", { date: past?.generated_at ? formatDate(past.generated_at, i18n.language) : viewing })}</DialogTitle>
            <DialogDescription>
              {past ? <>{t("fixPlan.history.problems", { count: past.counts?.problems ?? 0 })} · {planWho(t, past.drafted_by, past.draft?.effort)}
                {past.progress && <> · {t("fixPlan.history.progress", { resolved: past.progress.resolved, total: past.progress.total })}</>}</> : " "}
            </DialogDescription>
          </DialogHeader>
          <div className="min-h-0 space-y-4 overflow-auto">
            {isLoading && <Loader2 className="size-4 animate-spin text-muted-foreground" />}
            {past && past.problems.length > 0 && (
              <ul className="divide-y" data-testid="fix-past-problems">{past.problems.map((p) => <ProblemRow key={p.id} p={p} open={p.open} />)}</ul>
            )}
            {past && (
              <details>
                <summary className="cursor-pointer text-sm font-medium">{t("fixPlan.prompt")}</summary>
                <pre className="mt-2 max-h-[50vh] overflow-auto rounded-md bg-well p-4 font-mono text-xs leading-relaxed whitespace-pre-wrap" data-testid="fix-past-text">{past.plan}</pre>
              </details>
            )}
          </div>
          {past && (
            <DialogFooter className="flex-wrap gap-2">
              {!past.current && (
                <Button variant="ghost" className="mr-auto text-destructive" onClick={() => window.confirm(t("fixPlan.history.confirmDelete")) && del.mutate(past.id)} disabled={del.isPending} data-testid="fix-past-delete"><Trash2 />{t("fixPlan.history.delete")}</Button>
              )}
              <Button variant="outline" asChild><a href={urls.fixPlanPast(pid, past.id, "md")} download><Download />{t("fixPlan.planFile")}</a></Button>
              <Button variant="outline" asChild><a href={urls.fixPlanPast(pid, past.id, "json")} download><Download />{t("fixPlan.problemsFile")}</a></Button>
              <Button onClick={() => copy(past.plan)} data-testid="fix-past-copy"><Copy />{t("fixPlan.copy")}</Button>
            </DialogFooter>
          )}
        </DialogContent>
      </Dialog>
    </Card>
  );
}

/** The Fix plan tab: make the plan, read the problems and the prompt, and the commands. */
export default function FixPlanTab({ project }: { project: Project }) {
  const { t, i18n } = useTranslation();
  const qc = useQueryClient();
  const copy = useCopy();
  const pid = project.id;
  const saved = project.settings.fix_model ?? "";
  const [model, setModel] = React.useState(saved);
  React.useEffect(() => setModel(saved), [saved]);
  const savedEffort = project.settings.fix_effort ?? "";
  const [effort, setEffort] = React.useState<string>(savedEffort);
  React.useEffect(() => setEffort(savedEffort), [savedEffort]);
  const dirty = model.trim() !== saved || effort !== savedEffort;
  const { data: cfg } = useQuery({ queryKey: ["config"], queryFn: api.config, staleTime: 60_000 });
  // every model of each installed agent CLI (cli:codex/gpt-6.2-astra…), then the API models
  const agents = (cfg?.cli_agents ?? []).filter((a) => a.installed).map((a) => a.name);
  const agentModels = useQueries({
    queries: agents.map((name) => ({ queryKey: ["agent-models", name], queryFn: () => api.agentModels(name), staleTime: 5 * 60_000 })),
  });
  const options: ComboOption[] = React.useMemo(() => {
    const out: ComboOption[] = [];
    agents.forEach((name, i) => {
      const group = AGENT_NAMES[name] ?? name;
      out.push({ value: `cli:${name}`, hint: t("fixPlan.agentDefault"), group });
      for (const m of agentModels[i]?.data?.models ?? []) out.push({ value: `cli:${name}/${m.id}`, hint: m.label, group });
    });
    for (const m of cfg?.suggested_models ?? []) {
      if (m !== "demo" && !m.startsWith("cli:")) out.push({ value: m, group: t("fixPlan.apiModels") });
    }
    return out;
  }, [agents.join(","), agentModels.map((q) => q.dataUpdatedAt).join(","), cfg, t]);
  const loadingModels = agentModels.some((q) => q.isLoading);
  const save = useMutation({
    mutationFn: () => api.saveSettings(pid, { fix_model: model.trim() || null, fix_effort: (effort || null) as typeof project.settings.fix_effort }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["project", pid] });
      qc.invalidateQueries({ queryKey: ["fixplan", pid] });
      toast.success(t("fixPlan.modelSaved"));
    },
    onError: (e: Error) => toast.error(e.message),
  });
  const { data } = useQuery({ queryKey: ["fixplan", pid], queryFn: () => api.fixPlan(pid), enabled: !!project.summary });
  const { data: probs } = useQuery({
    queryKey: ["fixplan-problems", pid, data?.generated_at],
    queryFn: () => api.fixPlanProblems(pid),
    enabled: !!data?.exists,
  });
  const make = useMutation({
    mutationFn: async (noModel: boolean) => {
      if (!noModel && dirty) await save.mutateAsync();  // the model you typed is kept for next time
      return api.makeFixPlan(pid, noModel ? { no_model: true } : { model: model.trim() || null, effort: effort || null });
    },
    onSuccess: (d: FixPlanInfo) => {
      qc.setQueryData(["fixplan", pid], d);
      qc.invalidateQueries({ queryKey: ["fixplan-history", pid] });
      if (d.draft?.error) toast.warning(t("fixPlan.draftFailed", { model: d.draft.model, error: d.draft.error }), { duration: 10000 });
      else toast.success(t("fixPlan.written", { count: d.counts?.problems ?? 0 }));
    },
    onError: (e: Error) => toast.error(e.message, { duration: 8000 }),
  });
  const defaultModel = data?.default_model || "cli:claude/opus";
  const folder = data?.folder || project.folder;
  const c = data?.counts;

  if (!project.summary) return <EmptyState icon={<ClipboardList />} title={t("project.notChecked")} body={t("fixPlan.needsCheck")} />;

  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_420px]" data-testid="fix-plan">
      <div className="min-w-0 space-y-6">
        <Card>
          <CardContent className="space-y-4 pt-6">
            <div className="space-y-1.5">
              <h2 className="flex items-center gap-2 font-serif text-xl font-semibold"><ClipboardList className="size-5 text-muted-foreground" />{t("fixPlan.title")}</h2>
              <p className="text-sm leading-relaxed text-ink-2">{t("fixPlan.hint")}</p>
            </div>
            <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
              <div className="flex-1 space-y-1.5">
                <label className="text-xs text-muted-foreground">{t("fixPlan.model")} · {t("fixPlan.effort")}</label>
                <div className="flex gap-2">
                  <Combobox value={model} onChange={setModel} options={options} placeholder={defaultModel} ariaLabel={t("fixPlan.model")}
                    className="flex-1" loading={loadingModels} emptyText={t("fixPlan.noModelMatch")} testId="fix-model" />
                  <div className="w-44 shrink-0" data-testid="fix-effort">
                    <Select ariaLabel={t("fixPlan.effort")} value={effort || "__default"} onValueChange={(v) => setEffort(v === "__default" ? "" : v)}
                      options={[{ value: "__default", label: t("fixPlan.effortDefault", { level: t(`fixPlan.efforts.${data?.default_effort ?? "high"}`) }) },
                        ...EFFORTS.map((e) => ({ value: e, label: t(`fixPlan.efforts.${e}`) }))]} />
                  </div>
                  {dirty && <Button variant="outline" onClick={() => save.mutate()} disabled={save.isPending || make.isPending} data-testid="fix-model-save">{t("fixPlan.saveModel")}</Button>}
                </div>
                <p className="text-[11px] text-muted-foreground">{saved ? t("fixPlan.modelSavedHint", { model: saved }) : t("fixPlan.modelDefaultHint", { model: defaultModel })}</p>
              </div>
              <div className="flex gap-2">
                <Button onClick={() => make.mutate(false)} disabled={make.isPending} data-testid="fix-plan-make"><Wand2 />{data?.exists ? t("fixPlan.remake") : t("fixPlan.make")}</Button>
                <Button variant="outline" onClick={() => make.mutate(true)} disabled={make.isPending} title={t("fixPlan.noModelHint")} data-testid="fix-plan-no-model">{t("fixPlan.noModel")}</Button>
              </div>
            </div>
            {make.isPending && (
              <div className="space-y-1.5" data-testid="fix-plan-busy">
                <Progress indeterminate />
                <p className="flex items-center gap-1.5 text-xs text-muted-foreground"><Loader2 className="size-3 animate-spin" />{make.variables ? t("fixPlan.writingNoModel") : t("fixPlan.writing", { model: `${model.trim() || defaultModel} · ${t(`fixPlan.efforts.${effort || data?.default_effort || "high"}`)}` })}</p>
              </div>
            )}
            {data?.exists && c && (
              <div className="space-y-3 border-t pt-4">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <p className="text-sm text-ink-2" data-testid="fix-plan-counts">{t("fixPlan.counts", { count: c.problems, high: c.high, medium: c.medium, low: c.low, decisions: c.decisions })}</p>
                  <p className="text-xs text-muted-foreground">{data.drafted_by ? t("fixPlan.draftedBy", { model: data.draft?.effort ? `${data.drafted_by} · ${t(`fixPlan.efforts.${data.draft.effort}`)}` : data.drafted_by }) : t("fixPlan.draftedByCode")}{data.generated_at && ` · ${formatDate(data.generated_at, i18n.language)}`}</p>
                </div>
                {data.outdated && <Alert variant="warning"><p>{t("fixPlan.outdated")}</p></Alert>}
                <div className="flex flex-wrap gap-2">
                  <Button onClick={() => data.plan && copy(data.plan)} data-testid="fix-plan-copy"><Copy />{t("fixPlan.copy")}</Button>
                  <Button variant="outline" asChild><a href={urls.fixPlan(pid, "md")} download><Download />{t("fixPlan.planFile")}</a></Button>
                  <Button variant="outline" asChild><a href={urls.fixPlan(pid, "json")} download><Download />{t("fixPlan.problemsFile")}</a></Button>
                </div>
                {folder && <p className="text-xs break-all text-muted-foreground">{t("fixPlan.savedIn")} <span className="font-mono">{folder}</span></p>}
              </div>
            )}
          </CardContent>
        </Card>

        {probs && probs.problems.length > 0 && (
          <Card>
            <CardHeader><CardTitle>{t("fixPlan.problems", { count: probs.problems.length })}</CardTitle></CardHeader>
            <CardContent>
              <ul className="divide-y" data-testid="fix-plan-problems">{probs.problems.map((p) => <ProblemRow key={p.id} p={p} />)}</ul>
            </CardContent>
          </Card>
        )}

        {data?.exists && data.plan && (
          <Card>
            <CardHeader className="flex flex-row items-center justify-between">
              <CardTitle>{t("fixPlan.prompt")}</CardTitle>
              <Button variant="ghost" size="sm" onClick={() => copy(data.plan!)}><Copy />{t("fixPlan.copy")}</Button>
            </CardHeader>
            <CardContent>
              <pre className="max-h-[70vh] overflow-auto rounded-md bg-well p-4 font-mono text-xs leading-relaxed whitespace-pre-wrap" data-testid="fix-plan-text">{data.plan}</pre>
            </CardContent>
          </Card>
        )}
      </div>
      <div className="space-y-6 lg:sticky lg:top-4 lg:self-start">
        <FixPlanHistory pid={pid} currentId={data?.id} />
        <Commands folder={folder} model={model.trim()} effort={effort} />
      </div>
    </div>
  );
}

/** A visible way into the Fix plan tab from the Overview. */
export function FixPlanLink({ project }: { project: Project }) {
  const { t } = useTranslation();
  return (
    <Button variant="outline" asChild data-testid="overview-fix-plan">
      <Link to={`/projects/${project.id}/fixplan`}><ClipboardList />{t("fixPlan.cta")}</Link>
    </Button>
  );
}
