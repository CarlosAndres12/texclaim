import * as React from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import {
  ArrowLeft, BookMarked, ClipboardList, Eye, FileSearch, FileText, LayoutDashboard, ListChecks, Loader2, Network, Pencil, Play, Settings2, Square, Workflow, Zap,
} from "lucide-react";
import { api, ApiError, urls, type RunEvent } from "@/lib/api";
import { friendlyError } from "@/lib/errors";
import { flushSaves } from "@/lib/pending";
import NotFound from "./NotFound";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/misc";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ErrorState } from "@/components/common";
import OverviewTab from "./project/Overview";
import RunTab from "./project/Run";
import FindingsTab from "./project/Findings";
import ClaimsTab from "./project/Claims";
import FixPlanTab from "@/components/FixPlan";
import DependenciesTab from "./project/Dependencies";
import DocumentTab from "./project/Document";
import SourcesTab from "./project/Sources";
import GraphTab from "./project/Graph";
import SettingsTab from "./project/Settings";
import { ProfileProvider } from "@/lib/profile";

const TABS = ["overview", "run", "findings", "fixplan", "claims", "dependencies", "document", "sources", "graph", "settings"] as const;
export type TabName = (typeof TABS)[number];

export interface RunState {
  events: RunEvent[];
  running: boolean;
  start: (opts?: { force?: boolean; dry_run?: boolean; recheck?: "cascaded" }) => void;
  cancel: () => void;
  starting: boolean;
  /** follow a job the server started (e.g. "Check links") */
  follow: () => void;
}

export const RunContext = React.createContext<RunState | null>(null);
export const useRun = () => React.useContext(RunContext)!;

function useRunEvents(pid: string, watching = false): RunState {
  const qc = useQueryClient();
  const { t } = useTranslation();
  const [events, setEvents] = React.useState<RunEvent[]>([]);
  const [running, setRunning] = React.useState(false);
  const esRef = React.useRef<EventSource | null>(null);

  const follow = React.useCallback(() => {
    esRef.current?.close();
    const es = new EventSource(urls.events(pid));
    esRef.current = es;
    setEvents([]);
    setRunning(true);
    es.onmessage = (m) => {
      const e = JSON.parse(m.data) as RunEvent;
      setEvents((prev) => (prev.some((x) => x.seq === e.seq) ? prev : [...prev, e]));
      if (e.type === "done" || e.type === "error") {
        qc.invalidateQueries({ queryKey: ["project", pid] });
        qc.invalidateQueries({ queryKey: ["report", pid] });
        qc.invalidateQueries({ queryKey: ["sources", pid] });
        qc.invalidateQueries({ queryKey: ["graph", pid] });
        qc.invalidateQueries({ queryKey: ["projects"] });
        qc.invalidateQueries({ queryKey: ["stale", pid] });
        qc.invalidateQueries({ queryKey: ["recheck", pid] });
        qc.invalidateQueries({ queryKey: ["watch", pid] });
        qc.invalidateQueries({ queryKey: ["links-estimate", pid] });
        qc.invalidateQueries({ queryKey: ["cascade-preview", pid] });
        qc.invalidateQueries({ queryKey: ["corpus", pid] });
      }
      if (e.type === "done" && e.kind === "index") toast.success(t("folder.indexed", { documents: e.documents ?? 0, unreadable: e.unreadable_documents ?? 0 }));
      else if (e.type === "done" && e.kind === "links") toast.success(t("checkLinks.done", { verified: e.verified, calls: e.calls }));
      else if (e.type === "done") toast.success(e.dry_run ? t("run.estimateDone") : t("run.done"));
      if (e.type === "error") toast.error(friendlyError(e.message ?? t("run.failed"), t));
    };
    const end = () => { setRunning(false); es.close(); };
    es.addEventListener("end", end);
    es.addEventListener("idle", end);
    es.onerror = () => { if (es.readyState === EventSource.CLOSED) setRunning(false); };
  }, [pid, qc, t]);

  // Pick up a run that is already in progress (page reload) or replay the last one's log
  React.useEffect(() => {
    let alive = true;
    api.currentRun(pid).then((r) => {
      if (!alive) return;
      if (r.state === "running") follow();
      else if (r.log) setEvents(r.log);
    }).catch(() => undefined);
    return () => { alive = false; esRef.current?.close(); };
  }, [pid, follow]);

  // "Re-check when files change": runs start on the server; follow them when they do
  const runningRef = React.useRef(running);
  runningRef.current = running;
  React.useEffect(() => {
    if (!watching) return;
    const timer = window.setInterval(() => {
      if (runningRef.current) return;
      api.currentRun(pid).then((r) => { if (r.state === "running") follow(); }).catch(() => undefined);
    }, 4000);
    return () => window.clearInterval(timer);
  }, [pid, watching, follow]);

  const startM = useMutation({
    mutationFn: async (opts: { force?: boolean; dry_run?: boolean; recheck?: "cascaded" }) => {
      await flushSaves(); // unsaved settings are saved before the run starts
      return api.startRun(pid, opts);
    },
    onSuccess: () => follow(),
    onError: (e: Error) => {
      if (/already in progress/i.test(e.message)) follow(); // double click: just follow the run
      else toast.error(friendlyError(e, t));
    },
  });
  const cancelM = useMutation({ mutationFn: () => api.cancelRun(pid) });
  return {
    events, running,
    start: (opts = {}) => startM.mutate(opts),
    cancel: () => cancelM.mutate(),
    starting: startM.isPending,
    follow,
  };
}

/** The manuscript changed since the report: say so, and offer a check (PLAN_V4 §15.1). */
function StaleBanner({ pid, watching, onRun }: { pid: string; watching: boolean; onRun: () => void }) {
  const { t } = useTranslation();
  const { data } = useQuery({
    queryKey: ["stale", pid],
    queryFn: () => api.stale(pid),
    refetchInterval: 20_000,
    refetchOnWindowFocus: true,
    retry: false,
  });
  if (!data || data.running || !data.files_changed.length) return null;
  const text = data.claims_changed
    ? t("cascade.stale", { count: data.claims_changed })
    : t("cascade.staleFiles", { files: data.files_changed.slice(0, 3).join(", ") });
  return (
    <div className="flex flex-wrap items-center gap-3 rounded-lg border border-partial/40 bg-partial/5 px-4 py-2.5 text-sm" role="status" data-testid="stale-banner" data-count={data.claims_changed}>
      <span className="flex-1">{text}{watching && <span className="ml-2 text-xs text-muted-foreground"><Eye className="mr-1 inline size-3.5" />{t("cascade.watching")}</span>}</span>
      <Button size="sm" variant="outline" onClick={onRun} data-testid="stale-run"><Play />{t("cascade.staleRun")}</Button>
    </div>
  );
}

function Title({ pid, name }: { pid: string; name: string }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [edit, setEdit] = React.useState(false);
  const [value, setValue] = React.useState(name);
  React.useEffect(() => setValue(name), [name]);
  const save = useMutation({
    mutationFn: () => api.rename(pid, value),
    onSuccess: () => { setEdit(false); qc.invalidateQueries({ queryKey: ["project", pid] }); },
  });
  if (edit)
    return (
      <form onSubmit={(e) => { e.preventDefault(); save.mutate(); }} className="flex items-center gap-2">
        <Input autoFocus value={value} onChange={(e) => setValue(e.target.value)} className="h-10 w-80 font-serif text-xl font-semibold" aria-label={t("project.rename")} onBlur={() => save.mutate()} />
      </form>
    );
  return (
    <button className="group flex min-w-0 items-center gap-2 text-left cursor-pointer" onClick={() => setEdit(true)} title={t("project.rename")}>
      <h1 className="truncate font-serif text-[28px] leading-tight font-semibold tracking-[-0.015em]">{name}</h1>
      <Pencil className="size-4 shrink-0 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100" />
    </button>
  );
}

export default function ProjectPage() {
  const { id = "", tab = "overview" } = useParams();
  const { t } = useTranslation();
  const nav = useNavigate();
  const [watching, setWatching] = React.useState(false);
  const run = useRunEvents(id, watching);
  const { data: project, isLoading, error, refetch } = useQuery({
    queryKey: ["project", id],
    queryFn: () => api.project(id),
    refetchInterval: run.running ? 3000 : false,
  });
  React.useEffect(() => setWatching(!!project?.external && !!project?.settings.watch), [project?.external, project?.settings.watch]);
  const active: TabName = (TABS as readonly string[]).includes(tab) ? (tab as TabName) : "overview";

  if (isLoading) return <div className="space-y-4"><Skeleton className="h-10 w-80" /><Skeleton className="h-10 w-full" /><Skeleton className="h-96" /></div>;
  if (error instanceof ApiError && (error.status === 404 || error.status === 400)) return <NotFound />;
  if (error || !project) return <ErrorState error={error ?? "not found"} onRetry={() => refetch()} />;
  if (tab !== "overview" && !(TABS as readonly string[]).includes(tab)) return <NotFound />;

  const icons: Record<TabName, React.ReactNode> = {
    overview: <LayoutDashboard />, run: <Zap />, findings: <FileSearch />, fixplan: <ClipboardList />, claims: <ListChecks />, dependencies: <Workflow />, document: <FileText />,
    sources: <BookMarked />, graph: <Network />, settings: <Settings2 />,
  };
  return (
    <RunContext.Provider value={run}>
      <ProfileProvider profile={project.profile}>
      <div className="space-y-6">
        <div className="flex flex-col gap-3 pt-1 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex min-w-0 items-center gap-2">
            <Button variant="ghost" size="icon" asChild><Link to="/" aria-label={t("app.back")}><ArrowLeft /></Link></Button>
            <Title pid={id} name={project.name} />
            {project.external && <span className="hidden truncate rounded-sm bg-well px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground md:inline" title={project.folder}>{project.folder.split("/").slice(-2).join("/")}</span>}
          </div>
          <div className="flex items-center gap-2">
            {run.running ? (
              <Button variant="outline" onClick={run.cancel} data-testid="stop-run"><Square />{t("run.cancel")}</Button>
            ) : (
              <Button onClick={() => { run.start(); nav(`/projects/${id}/run`); }} disabled={run.starting} data-testid="start-run">
                {run.starting ? <Loader2 className="animate-spin" /> : <Play />}{t("project.checkNow")}
              </Button>
            )}
          </div>
        </div>
        {project.summary && !run.running && (
          <StaleBanner pid={id} watching={!!project.external && !!project.settings.watch}
            onRun={() => { run.start(); nav(`/projects/${id}/run`); }} />
        )}
        <Tabs value={active} onValueChange={(v) => nav(`/projects/${id}/${v === "overview" ? "" : v}`)}>
          <div className="-mx-1 -mt-2 overflow-x-auto border-b px-1 scrollbar-thin max-sm:[mask-image:linear-gradient(to_right,#000_85%,transparent)]">
            <TabsList>
              {TABS.map((k) => (
                <TabsTrigger key={k} value={k} data-testid={`tab-${k}`} className="max-sm:[&>svg:first-child]:hidden" ref={(el) => { if (el && k === active) el.scrollIntoView({ block: "nearest", inline: "nearest" }); }}>
                  {icons[k]}
                  {t(`project.${k}`)}
                  {k === "run" && run.running && <Loader2 className="animate-spin text-primary" />}
                  {k === "findings" && project.summary?.findings ? (
                    <span className="ml-0.5 font-serif text-[13px] font-bold text-pencil tabular-nums">{project.summary.findings}</span>
                  ) : null}
                </TabsTrigger>
              ))}
            </TabsList>
          </div>
        </Tabs>
        <div>
          {active === "overview" && <OverviewTab project={project} />}
          {active === "run" && <RunTab project={project} />}
          {active === "findings" && <FindingsTab project={project} />}
          {active === "fixplan" && <FixPlanTab project={project} />}
          {active === "claims" && <ClaimsTab project={project} />}
          {active === "dependencies" && <DependenciesTab project={project} />}
          {active === "document" && <DocumentTab project={project} />}
          {active === "sources" && <SourcesTab project={project} />}
          {active === "graph" && <GraphTab project={project} />}
          {active === "settings" && <SettingsTab project={project} />}
        </div>
      </div>
      </ProfileProvider>
    </RunContext.Provider>
  );
}
