import * as React from "react";
import { Link, useNavigate } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { FileText, Folder, Loader2, MoreHorizontal, Plus, Search, Trash2 } from "lucide-react";
import { api, type Project } from "@/lib/api";
import { formatDate } from "@/lib/utils";
import { friendlyError } from "@/lib/errors";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/misc";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown";
import { Dropzone, EmptyState, ErrorState, PageHeader, VerdictBar } from "@/components/common";

function NewProjectDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const { t } = useTranslation();
  const nav = useNavigate();
  const qc = useQueryClient();
  const [files, setFiles] = React.useState<File[]>([]);
  const [name, setName] = React.useState("");
  const [path, setPath] = React.useState("");
  const [url, setUrl] = React.useState("");
  const [tab, setTab] = React.useState("upload");

  const create = useMutation({
    mutationFn: () => (tab === "upload" ? api.createProject(files, name) : tab === "url" ? api.openUrl(url.trim(), name) : api.openLocal(path, name)),
    onSuccess: (p) => {
      toast.success(t("newProject.created"));
      qc.invalidateQueries({ queryKey: ["projects"] });
      onOpenChange(false);
      setFiles([]); setName(""); setPath(""); setUrl("");
      nav(`/projects/${p.id}/settings`);
    },
    onError: (e: Error) => toast.error(friendlyError(e, t), { duration: 8000 }),
  });

  const canSubmit = tab === "upload" ? files.length > 0 : tab === "url" ? /^https?:\/\/\S+$/i.test(url.trim()) : path.trim().startsWith("/") || /^[A-Za-z]:\\/.test(path.trim());
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl" closeLabel={t("app.close")}>
        <DialogHeader>
          <DialogTitle>{t("newProject.title")}</DialogTitle>
          <DialogDescription>{t("newProject.description")}</DialogDescription>
        </DialogHeader>
        <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); if (canSubmit) create.mutate(); }}>
          <div className="space-y-1.5">
            <Label htmlFor="pname">{t("newProject.name")}</Label>
            <Input id="pname" value={name} onChange={(e) => setName(e.target.value)} placeholder={t("newProject.namePlaceholder")} />
          </div>
          <Tabs value={tab} onValueChange={setTab}>
            <TabsList className="w-full">
              <TabsTrigger value="upload" className="flex-1">{t("newProject.tabUpload")}</TabsTrigger>
              <TabsTrigger value="local" className="flex-1">{t("newProject.tabLocal")}</TabsTrigger>
              <TabsTrigger value="url" className="flex-1" data-testid="tab-url">{t("newProject.tabUrl")}</TabsTrigger>
            </TabsList>
            <TabsContent value="upload" className="mt-3 space-y-2">
              <Dropzone files={files} onFiles={setFiles} />
              <p className="text-xs text-muted-foreground">{t("newProject.supported")}</p>
            </TabsContent>
            <TabsContent value="local" className="mt-3 space-y-1.5">
              <Label htmlFor="ppath">{t("newProject.localPath")}</Label>
              <Input id="ppath" value={path} onChange={(e) => setPath(e.target.value)} placeholder="/home/me/papers/my-paper" className="font-mono" />
              <p className="text-xs text-muted-foreground">{t("newProject.localHint")}</p>
            </TabsContent>
            <TabsContent value="url" className="mt-3 space-y-1.5">
              <Label htmlFor="purl">{t("newProject.url")}</Label>
              <Input id="purl" type="url" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://news.example.org/2026/article" className="font-mono" />
              <p className="text-xs text-muted-foreground">{t("newProject.urlHint")}</p>
            </TabsContent>
          </Tabs>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>{t("app.cancel")}</Button>
            <Button type="submit" disabled={!canSubmit || create.isPending} data-testid="create-project">
              {create.isPending ? <><Loader2 className="animate-spin" />{t("newProject.creating")}</> : tab === "upload" ? t("newProject.create") : tab === "url" ? t("newProject.fetch") : t("newProject.open")}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function ProjectCard({ p, onDelete }: { p: Project; onDelete: () => void }) {
  const { t, i18n } = useTranslation();
  const s = p.summary;
  return (
    <div className="group relative flex flex-col gap-5 rounded-lg border bg-card p-5 transition-[border-color,background-color] duration-150 hover:border-foreground/25 focus-within:border-foreground/40" data-testid="project-card">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <Link to={`/projects/${p.id}`} className="block truncate font-serif text-[19px] leading-tight font-semibold tracking-[-0.01em] after:absolute after:inset-0 after:content-[''] focus:outline-none">{p.name}</Link>
          <p className="mt-1 truncate text-xs text-muted-foreground">
            {p.running ? <span className="inline-flex items-center gap-1 text-foreground"><Loader2 className="size-3 animate-spin" />{t("home.running")}</span>
              : s?.finished ? t("home.lastCheck", { date: formatDate(s.finished, i18n.language) }) : t("home.notChecked")}
          </p>
        </div>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="ghost" size="icon-sm" className="relative z-10 -mt-1 -mr-2" aria-label={`${p.name}: ${t("app.delete")}`}><MoreHorizontal /></Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem onSelect={onDelete} className="text-destructive data-[highlighted]:text-destructive"><Trash2 />{t("app.delete")}</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
      {s ? (
        <div className="space-y-2.5">
          <div className="flex items-baseline justify-between gap-3">
            <span className={s.findings ? "font-serif text-[15px] font-semibold text-pencil" : "font-serif text-[15px] font-semibold text-supported"}>
              {s.findings ? t("home.findings", { count: s.findings }) : `✓ ${t("home.findings", { count: 0 })}`}
            </span>
            <span className="text-xs text-muted-foreground tabular-nums">{t("home.claims", { count: s.claims })}</span>
          </div>
          <VerdictBar counts={s.verdicts} />
        </div>
      ) : (
        <p className="text-xs text-muted-foreground">{t("home.notCheckedHint")}</p>
      )}
      {p.external && <p className="flex items-center gap-1 truncate font-mono text-[11px] text-muted-foreground" title={p.folder}><Folder className="size-3 shrink-0" />…/{p.folder.split("/").slice(-2).join("/")}</p>}
    </div>
  );
}

export default function HomePage() {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [open, setOpen] = React.useState(false);
  const [filter, setFilter] = React.useState("");
  const [toDelete, setToDelete] = React.useState<Project | null>(null);
  const { data, isLoading, error, refetch } = useQuery({
    queryKey: ["projects"],
    queryFn: api.projects,
    refetchInterval: (q) => (q.state.data?.some((p) => p.running) ? 2000 : false),
  });
  const del = useMutation({
    mutationFn: (id: string) => api.deleteProject(id),
    onSuccess: () => { toast.success(t("home.deleted")); qc.invalidateQueries({ queryKey: ["projects"] }); setToDelete(null); },
    onError: (e: Error) => toast.error(friendlyError(e, t)),
  });
  const shown = (data ?? []).filter((p) => p.name.toLowerCase().includes(filter.toLowerCase()));

  return (
    <div className="space-y-6">
      <PageHeader
        title={t("home.title")}
        description={t("home.subtitle")}
        actions={<Button onClick={() => setOpen(true)} data-testid="new-project"><Plus />{t("home.newProject")}</Button>}
      />
      {data && data.length > 3 && (
        <div className="relative max-w-sm">
          <Search className="absolute top-2.5 left-3 size-4 text-muted-foreground" />
          <Input className="pl-9" placeholder={t("home.filter")} value={filter} onChange={(e) => setFilter(e.target.value)} aria-label={t("home.filter")} />
        </div>
      )}
      {isLoading ? (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-40" />)}</div>
      ) : error ? (
        <ErrorState error={error} onRetry={() => refetch()} />
      ) : !data?.length ? (
        <EmptyState icon={<FileText />} title={t("home.empty")} body={t("home.emptyBody")}
          action={<Button onClick={() => setOpen(true)}><Plus />{t("home.newProject")}</Button>} />
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {shown.map((p) => <ProjectCard key={p.id} p={p} onDelete={() => setToDelete(p)} />)}
        </div>
      )}
      <NewProjectDialog open={open} onOpenChange={setOpen} />
      <Dialog open={!!toDelete} onOpenChange={(o) => !o && setToDelete(null)}>
        <DialogContent closeLabel={t("app.close")}>
          <DialogHeader>
            <DialogTitle>{t("home.deleteConfirm", { name: toDelete?.name })}</DialogTitle>
            <DialogDescription>{t("home.deleteBody")}</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setToDelete(null)}>{t("app.cancel")}</Button>
            <Button variant="destructive" disabled={del.isPending} onClick={() => toDelete && del.mutate(toDelete.id)} data-testid="confirm-delete">{t("app.delete")}</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
