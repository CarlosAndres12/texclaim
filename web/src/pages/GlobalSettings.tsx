import * as React from "react";
import { Link } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import {
  BookOpen, Bot, CheckCircle2, Cpu, Search, CircleSlash, FlaskConical, KeyRound, Loader2, Lock, RefreshCw, Save, Server, SlidersHorizontal, Trash2, XCircle,
} from "lucide-react";
import { api, type GlobalConfig, type LocalProbe, type TestResult } from "@/lib/api";
import { friendlyError } from "@/lib/errors";
import { cn } from "@/lib/utils";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import { Select } from "@/components/ui/select";
import { Combobox, type ComboOption } from "@/components/ui/combobox";
import { Alert, Skeleton } from "@/components/ui/misc";
import { ErrorState, PageHeader } from "@/components/common";

const AGENT_NAMES: Record<string, string> = {
  claude: "Claude Code",
  codex: "Codex (ChatGPT)",
  pi: "pi",
  agy: "Antigravity",
};
const PROVIDER_FOR_KEY: Record<string, string> = {
  ANTHROPIC_API_KEY: "anthropic/claude-haiku-5-5",
  OPENAI_API_KEY: "openai/gpt-5-mini",
  GEMINI_API_KEY: "gemini/gemini-2.5-flash",
  MISTRAL_API_KEY: "mistral/mistral-small-latest",
  DEEPSEEK_API_KEY: "deepseek/deepseek-chat",
  GROQ_API_KEY: "groq/llama-3.3-70b-versatile",
  OPENROUTER_API_KEY: "openrouter/anthropic/claude-haiku-5-5",
};

const PROVIDER_MODELS: Record<string, string[]> = {
  anthropic: ["claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"],
  openai: ["gpt-5-mini", "gpt-5"],
  gemini: ["gemini-2.5-flash", "gemini-2.5-pro"],
  mistral: ["mistral-small-latest", "mistral-large-latest"],
  deepseek: ["deepseek-chat", "deepseek-reasoner"],
  groq: ["llama-3.3-70b-versatile"],
  openrouter: ["anthropic/claude-haiku-5-5", "openai/gpt-5-mini"],
  azure: [],
};

/** Pick the model part after a fixed prefix (cli:claude/… or anthropic/…), test it, make it the default. */
function ModelPicker({ prefix, sep, initial, suggestions, placeholder, saved, onUse, emptyOk, loading, status }: {
  prefix: string; sep: string; initial: string; suggestions: (string | ComboOption)[]; placeholder: string;
  saved: string; onUse: (m: string) => void; emptyOk?: boolean; loading?: boolean; status?: React.ReactNode;
}) {
  const { t } = useTranslation();
  const [name, setName] = React.useState(initial);
  React.useEffect(() => setName(initial), [initial]);
  const [result, setResult] = React.useState<TestResult | null>(null);
  const full = name.trim() ? `${prefix}${sep}${name.trim()}` : emptyOk ? prefix : "";
  const test = useMutation({ mutationFn: (m: string) => api.testConfig({ target: "model", model: m }), onSuccess: setResult });
  const options = suggestions.map((o) => (typeof o === "string" ? { value: o } : o));
  return (
    <div className="space-y-1.5">
      <div className="flex items-center gap-1.5">
        <span className="shrink-0 font-mono text-xs text-muted-foreground">{prefix}{sep}</span>
        <Combobox value={name} onChange={(v) => { setName(v); setResult(null); }} options={options} placeholder={placeholder}
          ariaLabel={`${t("config.modelName")} ${prefix}`} className="flex-1" loading={loading} emptyText={t("config.noModelMatch")} />
      </div>
      {status}
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="outline" onClick={() => full && test.mutate(full)} disabled={!full || test.isPending}>
          {test.isPending ? <Loader2 className="animate-spin" /> : <FlaskConical />}{t("config.test")}
        </Button>
        <Button size="sm" variant="secondary" onClick={() => full && onUse(full)} disabled={!full || saved === full}>
          {saved === full && full ? t("config.isDefault") : t("config.useDefault")}
        </Button>
      </div>
      <TestBadge r={result} />
    </div>
  );
}

/** One agent CLI: its models come from the CLI itself when it can list them (never a model call). */
function AgentCard({ name, installed, saved, onUse }: { name: string; installed: boolean; saved: string; onUse: (m: string) => void }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["agent-models", name], queryFn: () => api.agentModels(name), enabled: installed, staleTime: 5 * 60_000 });
  const refresh = useMutation({
    mutationFn: () => api.agentModels(name, true),
    onSuccess: (d) => qc.setQueryData(["agent-models", name], d),
  });
  const d = q.data;
  const busy = q.isFetching || refresh.isPending;
  const options: ComboOption[] = (d?.models ?? []).map((m) => {
    const slash = name === "pi" ? m.id.indexOf("/") : -1;
    return { value: m.id, hint: m.label || undefined, group: slash > 0 ? m.id.slice(0, slash) : undefined };
  });
  const source = !d ? (busy ? t("config.agentModels.loading") : "")
    : d.source === "cli" ? t("config.agentModels.cli", { n: d.models.length, agent: AGENT_NAMES[name] })
    : d.source === "cache" ? t("config.agentModels.cache", { n: d.models.length })
    : name === "claude" ? t("config.agentModels.claude")
    : t("config.agentModels.curated", { agent: AGENT_NAMES[name] });
  return (
    <div className="space-y-2 rounded-lg border p-3" data-testid={`agent-${name}`}>
      <div className="flex items-center justify-between">
        <p className="font-medium">{AGENT_NAMES[name]}</p>
        <Badge variant="outline" className={installed ? "border-supported/40 text-supported" : "text-muted-foreground"}>
          {installed ? t("config.installed") : t("config.notInstalled")}
        </Badge>
      </div>
      {!installed && <p className="font-mono text-xs text-muted-foreground">cli:{name}</p>}
      {installed && (
        <ModelPicker prefix={`cli:${name}`} sep="/" emptyOk saved={saved} onUse={onUse}
          initial={savedPart(saved, `cli:${name}`, "/")} suggestions={options} loading={busy}
          placeholder={t("config.agentModelPlaceholder")}
          status={
            <div className="flex items-start gap-1 text-[11px] text-muted-foreground" data-testid={`agent-models-${name}`}>
              <span className="min-w-0 flex-1 break-words" title={d?.error ?? undefined}>{source}{d?.error ? ` (${d.error})` : ""}</span>
              {name !== "claude" && (
                <button type="button" onClick={() => refresh.mutate()} disabled={busy} aria-label={`${t("config.agentModels.refresh")} ${AGENT_NAMES[name]}`}
                  title={t("config.agentModels.refresh")} className="cursor-pointer rounded p-0.5 hover:bg-accent hover:text-foreground disabled:opacity-45">
                  <RefreshCw className={cn("size-3", busy && "animate-spin")} />
                </button>
              )}
            </div>
          } />
      )}
    </div>
  );
}

/** The part of the saved default model after prefix+sep, or "" when it belongs elsewhere. */
function savedPart(saved: string, prefix: string, sep: string) {
  return saved.startsWith(prefix + sep) ? saved.slice(prefix.length + sep.length) : "";
}

function TestBadge({ r }: { r?: TestResult | null }) {
  const { t } = useTranslation();
  if (!r) return null;
  return (
    <p className={cn("flex items-start gap-1.5 text-xs", r.ok ? "text-supported" : "text-destructive")} role="status" data-testid="test-result">
      {r.ok ? <CheckCircle2 className="mt-0.5 size-3.5 shrink-0" /> : <XCircle className="mt-0.5 size-3.5 shrink-0" />}
      <span className="break-words">{r.ok ? t("config.testOk", { s: r.seconds, reply: r.reply }) : friendlyError(r.error, t)}</span>
    </p>
  );
}

function useSave() {
  const qc = useQueryClient();
  const { t } = useTranslation();
  return useMutation({
    mutationFn: (values: Record<string, string | null>) => api.saveConfig(values),
    onSuccess: (cfg) => {
      qc.setQueryData(["config"], cfg);
      qc.invalidateQueries({ queryKey: ["health"] });
      qc.invalidateQueries({ queryKey: ["project"] }); // a project without its own model follows the default
      toast.success(t("config.saved"));
    },
    onError: (e: Error) => toast.error(friendlyError(e, t)),
  });
}

function SecretRow({ name, info, testTarget, testModel, provider, saved, onUse }: {
  name: string; info: GlobalConfig["secrets"][string]; testTarget?: "model" | "openalex" | "asta"; testModel?: string;
  provider?: string; saved?: string; onUse?: (m: string) => void;
}) {
  const { t } = useTranslation();
  const save = useSave();
  const [value, setValue] = React.useState("");
  const [result, setResult] = React.useState<TestResult | null>(null);
  const test = useMutation({
    mutationFn: () => api.testConfig({ target: testTarget ?? "model", model: testModel }),
    onSuccess: setResult,
  });
  return (
    <div className="grid gap-2 border-b py-3 last:border-0 md:grid-cols-[220px_1fr] md:items-start" data-testid={`secret-${name}`}>
      <div>
        <p className="text-sm font-medium">{info.label}</p>
        <p className="font-mono text-[11px] text-muted-foreground">{name}</p>
      </div>
      <div className="space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          {info.set ? (
            <Badge variant="outline" className="border-supported/40 text-supported"><Lock />{info.from_environment ? t("config.setInEnv") : t("config.set")}</Badge>
          ) : (
            <Badge variant="outline" className="text-muted-foreground"><CircleSlash />{t("config.notSet")}</Badge>
          )}
          <form className="flex min-w-0 flex-1 gap-2" onSubmit={(e) => { e.preventDefault(); if (value.trim()) save.mutate({ [name]: value.trim() }, { onSuccess: () => setValue("") }); }}>
            <Input type="password" autoComplete="off" value={value} onChange={(e) => setValue(e.target.value)}
              placeholder={info.set ? t("config.replacePlaceholder") : t("config.pastePlaceholder")} aria-label={`${info.label} ${name}`} className="min-w-0 font-mono" />
            <Button type="submit" size="sm" variant="outline" disabled={!value.trim() || save.isPending}><Save />{t("app.save")}</Button>
          </form>
          {info.set && !info.from_environment && (
            <Button variant="ghost" size="sm" onClick={() => save.mutate({ [name]: null })} aria-label={`${t("config.remove")} ${name}`}><Trash2 />{t("config.remove")}</Button>
          )}
          {info.set && !provider && (testTarget || testModel) && (
            <Button variant="outline" size="sm" onClick={() => test.mutate()} disabled={test.isPending}>
              {test.isPending ? <Loader2 className="animate-spin" /> : <FlaskConical />}{t("config.test")}
            </Button>
          )}
        </div>
        <TestBadge r={result} />
        {provider && onUse && (
          <div className="rounded-md border border-dashed p-2">
            <p className="mb-1.5 text-xs text-muted-foreground">{info.set ? t("config.providerModel") : t("config.providerModelNoKey")}</p>
            <ModelPicker prefix={provider} sep="/" saved={saved ?? ""} onUse={onUse}
              initial={savedPart(saved ?? "", provider, "/") || (testModel ? testModel.slice(provider.length + 1) : "")}
              suggestions={PROVIDER_MODELS[provider] ?? []} placeholder={provider === "azure" ? "<deployment>" : "model"} />
          </div>
        )}
      </div>
    </div>
  );
}

function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <div className="grid gap-2 border-b py-3 last:border-0 md:grid-cols-[220px_1fr] md:items-center">
      <div><Label>{label}</Label>{hint && <p className="mt-1 text-xs text-muted-foreground">{hint}</p>}</div>
      <div className="min-w-0">{children}</div>
    </div>
  );
}

function PlainInput({ name, value, placeholder, type = "text", className, onSave }: {
  name: string; value: string; placeholder?: string; type?: string; className?: string; onSave: (v: string) => void;
}) {
  const { t } = useTranslation();
  const [v, setV] = React.useState(value);
  React.useEffect(() => setV(value), [value]);
  return (
    <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); onSave(v.trim()); }}>
      <Input type={type} value={v} placeholder={placeholder} onChange={(e) => setV(e.target.value)} aria-label={name} className={cn("min-w-0 font-mono", className)} />
      <Button type="submit" size="sm" variant="outline" disabled={v.trim() === value}><Save />{t("app.save")}</Button>
      {value && <Button type="button" variant="ghost" size="sm" onClick={() => onSave("")} aria-label={`${t("config.remove")} ${name}`}><Trash2 /></Button>}
    </form>
  );
}

function LocalServer({ kind, cfg, saved, onUse }: {
  kind: "llamacpp" | "ollama"; cfg: GlobalConfig; saved: string; onUse: (m: string) => void;
}) {
  const { t } = useTranslation();
  const save = useSave();
  const [probe, setProbe] = React.useState<LocalProbe | null>(null);
  const [results, setResults] = React.useState<Record<string, TestResult>>({});
  const find = useMutation({ mutationFn: () => api.probeLocal(kind), onSuccess: setProbe });
  const test = useMutation({
    mutationFn: (m: string) => api.testConfig({ target: "model", model: m }),
    onSuccess: (r, m) => setResults((p) => ({ ...p, [m]: r })),
  });
  const plain = (k: string) => cfg.settings[k]?.value ?? "";
  const baseKey = kind === "llamacpp" ? "LLAMACPP_API_BASE" : "OLLAMA_API_BASE";
  return (
    <div className="space-y-1 rounded-lg border p-3" data-testid={`local-${kind}`}>
      <p className="font-medium">{t(`config.local.${kind}`)}</p>
      <p className="text-xs text-muted-foreground">{t(`config.local.${kind}Body`)}</p>
      <Field label={t("config.local.url")} hint={t("config.local.urlHint", { url: kind === "llamacpp" ? "http://127.0.0.1:8080/v1" : "http://localhost:11434" })}>
        <PlainInput name={baseKey} value={plain(baseKey)} placeholder={kind === "llamacpp" ? "http://127.0.0.1:8080/v1" : "http://localhost:11434"}
          onSave={(v) => save.mutate({ [baseKey]: v || null }, { onSuccess: () => setProbe(null) })} />
      </Field>
      {kind === "llamacpp" && (
        <>
          <SecretRow name="LLAMACPP_API_KEY" info={cfg.secrets.LLAMACPP_API_KEY} />
          <Field label={t("config.local.parallel")} hint={t("config.local.parallelHint")}>
            <PlainInput name="LLAMACPP_PARALLEL" type="number" className="w-28" value={plain("LLAMACPP_PARALLEL")} placeholder="1"
              onSave={(v) => save.mutate({ LLAMACPP_PARALLEL: v || null })} />
          </Field>
          <Field label={t("config.local.ctxSize")} hint={t("config.local.ctxSizeHint")}>
            <PlainInput name="LLAMACPP_CONTEXT" type="number" className="w-28" value={plain("LLAMACPP_CONTEXT")} placeholder="auto"
              onSave={(v) => save.mutate({ LLAMACPP_CONTEXT: v || null })} />
          </Field>
          <Field label={t("config.local.vision")} hint={t("config.local.visionHint")}>
            <div className="w-40"><Select ariaLabel={t("config.local.vision")} value={plain("LLAMACPP_VISION") || "auto"}
              onValueChange={(v) => save.mutate({ LLAMACPP_VISION: v === "auto" ? null : v })}
              options={(["auto", "yes", "no"] as const).map((v) => ({ value: v, label: t(`config.local.visionMode.${v}`) }))} /></div>
          </Field>
          <Field label={t("config.local.maxOutput")} hint={t("config.local.maxOutputHint")}>
            <PlainInput name="LLAMACPP_MAX_OUTPUT" type="number" className="w-28" value={plain("LLAMACPP_MAX_OUTPUT")} placeholder="16384"
              onSave={(v) => save.mutate({ LLAMACPP_MAX_OUTPUT: v || null })} />
          </Field>
        </>
      )}
      <div className="space-y-2 pt-2">
        <Button size="sm" variant="outline" onClick={() => find.mutate()} disabled={find.isPending} data-testid={`find-${kind}`}>
          {find.isPending ? <Loader2 className="animate-spin" /> : <Search />}{t("config.local.find")}
        </Button>
        {probe && !probe.ok && (
          <p className="flex items-start gap-1.5 text-xs text-destructive" role="status">
            <XCircle className="mt-0.5 size-3.5 shrink-0" /><span className="break-words">{t("config.local.unreachable", { base: probe.base })} {probe.error}</span>
          </p>
        )}
        {probe?.ok && probe.models.length === 0 && <p className="text-xs text-muted-foreground">{t("config.local.noModels")}</p>}
        {probe?.ok && probe.context_window ? <p className="text-xs text-muted-foreground">{t("config.local.context", { n: probe.context_window })}</p> : null}
        {probe?.models.map((m) => (
          <div key={m} className="space-y-1 rounded-md border px-2 py-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <span className="min-w-0 flex-1 break-all font-mono text-xs">{m}</span>
              <Button size="sm" variant="outline" onClick={() => test.mutate(m)} disabled={test.isPending && test.variables === m}>
                {test.isPending && test.variables === m ? <Loader2 className="animate-spin" /> : <FlaskConical />}{t("config.test")}
              </Button>
              <Button size="sm" variant="secondary" onClick={() => onUse(m)} disabled={saved === m}>
                {saved === m ? t("config.isDefault") : t("config.useDefault")}
              </Button>
            </div>
            <TestBadge r={results[m]} />
          </div>
        ))}
      </div>
    </div>
  );
}

export default function GlobalSettingsPage() {
  const { t } = useTranslation();
  const { data: cfg, isLoading, error, refetch } = useQuery({ queryKey: ["config"], queryFn: api.config });
  const save = useSave();
  const [model, setModel] = React.useState<string>("");
  const [custom, setCustom] = React.useState(false);
  const [email, setEmail] = React.useState("");
  const [reviewer, setReviewer] = React.useState("");
  const [result, setResult] = React.useState<TestResult | null>(null);
  React.useEffect(() => {
    if (!cfg) return;
    setModel(cfg.settings.TEXCLAIM_MODEL?.value ?? "");
    setEmail(cfg.settings.TEXCLAIM_CONTACT_EMAIL?.value ?? "");
    setReviewer(cfg.settings.TEXCLAIM_REVIEWER?.value ?? "");
  }, [cfg]);
  const test = useMutation({ mutationFn: (m: string) => api.testConfig({ target: "model", model: m }), onSuccess: setResult });

  if (isLoading) return <div className="space-y-4"><Skeleton className="h-10 w-72" /><Skeleton className="h-64" /><Skeleton className="h-96" /></div>;
  if (error || !cfg) return <ErrorState error={error} onRetry={() => refetch()} />;

  const saved = cfg.settings.TEXCLAIM_MODEL?.value ?? "";
  const isCustom = custom || (!!model && !cfg.suggested_models.includes(model));
  const providers = Object.entries(cfg.secrets).filter(([k]) => !["OPENALEX_API_KEY", "ASTA_API_KEY", "LLAMACPP_API_KEY"].includes(k));
  const useModel = (m: string) => { setModel(m); setCustom(false); save.mutate({ TEXCLAIM_MODEL: m }); };
  const plain = (k: string) => cfg.settings[k]?.value ?? "";

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <PageHeader title={t("config.title")} description={t("config.subtitle")}
        actions={<Button variant="outline" asChild><Link to="/help#setup"><BookOpen />{t("config.guide")}</Link></Button>} />
      <Alert variant="info"><Lock /><p>{t("config.secrecy", { file: cfg.file })}</p></Alert>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2"><Server className="size-4" />{t("config.modelTitle")}</CardTitle>
          <CardDescription>{t("config.modelBody")}</CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="flex flex-col gap-2 md:flex-row md:items-center">
            <div className="md:w-96">
              <Select ariaLabel={t("config.defaultModel")} value={isCustom ? "__custom" : model || "__none"}
                onValueChange={(v) => { if (v === "__custom") setCustom(true); else { setCustom(false); setModel(v === "__none" ? "" : v); } }}
                options={[
                  { value: "__none", label: t("config.noDefault") },
                  ...cfg.suggested_models.map((m) => ({
                    value: m, label: m,
                    hint: m.startsWith("cli:") ? t("settings.cliHint", { agent: AGENT_NAMES[m.slice(4)] ?? m }) : m === "demo" ? t("settings.demoHint") : undefined,
                  })),
                  { value: "__custom", label: t("settings.custom") },
                ]} />
            </div>
            {isCustom && <Input className="font-mono md:w-80" placeholder="provider/model or cli:claude/haiku" value={model} onChange={(e) => setModel(e.target.value)} aria-label={t("settings.customModel")} />}
            <div className="flex gap-2">
              <Button onClick={() => save.mutate({ TEXCLAIM_MODEL: model || null })} disabled={model === saved || save.isPending} data-testid="save-default-model"><Save />{t("app.save")}</Button>
              <Button variant="outline" onClick={() => model && test.mutate(model)} disabled={!model || test.isPending} data-testid="test-default-model">
                {test.isPending ? <Loader2 className="animate-spin" /> : <FlaskConical />}{t("config.test")}
              </Button>
            </div>
          </div>
          <TestBadge r={result} />
          <p className="text-xs text-muted-foreground">{t("config.modelFormats")}</p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2"><Bot className="size-4" />{t("config.agentsTitle")}</CardTitle>
          <CardDescription>{t("config.agentsBody")}</CardDescription>
        </CardHeader>
        <CardContent className="grid gap-3 md:grid-cols-2">
          {cfg.cli_agents.map((a) => <AgentCard key={a.name} name={a.name} installed={a.installed} saved={saved} onUse={useModel} />)}
          <p className="text-xs text-muted-foreground md:col-span-2">{t("config.agentsSafety")}</p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2"><Cpu className="size-4" />{t("config.local.title")}</CardTitle>
          <CardDescription>{t("config.local.body")}</CardDescription>
        </CardHeader>
        <CardContent className="grid gap-3">
          <LocalServer kind="llamacpp" cfg={cfg} saved={saved} onUse={useModel} />
          <LocalServer kind="ollama" cfg={cfg} saved={saved} onUse={useModel} />
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2"><KeyRound className="size-4" />{t("config.keysTitle")}</CardTitle>
          <CardDescription>{t("config.keysBody")}</CardDescription>
        </CardHeader>
        <CardContent>
          {providers.map(([k, info]) => (
            <SecretRow key={k} name={k} info={info} testModel={PROVIDER_FOR_KEY[k]}
              provider={k.replace(/_API_KEY$/, "").toLowerCase()} saved={saved} onUse={useModel} />
          ))}
          <Field label={t("config.azureBase")} hint={t("config.azureBaseHint")}>
            <PlainInput name="AZURE_API_BASE" value={plain("AZURE_API_BASE")} placeholder="https://<resource>.openai.azure.com"
              onSave={(v) => save.mutate({ AZURE_API_BASE: v || null })} />
          </Field>
          <Field label={t("config.azureVersion")} hint={t("config.azureVersionHint")}>
            <PlainInput name="AZURE_API_VERSION" value={plain("AZURE_API_VERSION")} placeholder="2024-10-21" className="md:w-48"
              onSave={(v) => save.mutate({ AZURE_API_VERSION: v || null })} />
          </Field>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2"><BookOpen className="size-4" />{t("config.sourcesTitle")}</CardTitle>
          <CardDescription>{t("config.sourcesBody")}</CardDescription>
        </CardHeader>
        <CardContent>
          <SecretRow name="OPENALEX_API_KEY" info={cfg.secrets.OPENALEX_API_KEY} testTarget="openalex" />
          <SecretRow name="ASTA_API_KEY" info={cfg.secrets.ASTA_API_KEY} testTarget="asta" />
          <Field label={t("config.email")} hint={t("config.emailHint")}>
            <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); save.mutate({ TEXCLAIM_CONTACT_EMAIL: email || null }); }}>
              <Input type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="name@university.edu" aria-label={t("config.email")} />
              <Button type="submit" size="sm" variant="outline" disabled={email === plain("TEXCLAIM_CONTACT_EMAIL") || save.isPending}><Save />{t("app.save")}</Button>
            </form>
          </Field>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2"><SlidersHorizontal className="size-4" />{t("config.defaultsTitle")}</CardTitle>
          <CardDescription>{t("config.defaultsBody")}</CardDescription>
        </CardHeader>
        <CardContent>
          <Field label={t("settings.reportLanguage")}>
            <div className="md:w-72"><Select ariaLabel={t("settings.reportLanguage")} value={plain("TEXCLAIM_REPORT_LANGUAGE") || "auto"}
              onValueChange={(v) => save.mutate({ TEXCLAIM_REPORT_LANGUAGE: v === "auto" ? null : v })}
              options={(["auto", "en", "es"] as const).map((l) => ({ value: l, label: t(`settings.lang.${l}`) }))} /></div>
          </Field>
          <Field label={t("settings.claimScope")} hint={t("settings.claimScopeHint")}>
            <div className="md:w-72"><Select ariaLabel={t("settings.claimScope")} value={plain("TEXCLAIM_CLAIM_SCOPE") || "auto"}
              onValueChange={(v) => save.mutate({ TEXCLAIM_CLAIM_SCOPE: v === "auto" ? null : v })}
              options={(["auto", "sentence", "two", "paragraph"] as const).map((sc) => ({ value: sc, label: t(`settings.scope.${sc}`) }))} /></div>
          </Field>
          <Field label={t("figures.visionModel")} hint={t("figures.visionModelHint")}>
            <PlainInput name="TEXCLAIM_VISION_MODEL" value={plain("TEXCLAIM_VISION_MODEL")} placeholder={cfg.settings.TEXCLAIM_MODEL?.value || "cli:claude"}
              onSave={(v) => save.mutate({ TEXCLAIM_VISION_MODEL: v.trim() || null })} />
            <p className="mt-1 text-xs text-muted-foreground" data-testid="vision-status">
              {cfg.vision?.model ? t("figures.visionUses", { model: cfg.vision.model }) : cfg.vision ? t("figures.visionNone", { why: cfg.vision.why }) : ""}
            </p>
          </Field>
          <Field label={t("settings.budget")} hint={t("config.budgetDefaultHint")}>
            <BudgetInput value={plain("TEXCLAIM_MAX_USD")} onSave={(v) => save.mutate({ TEXCLAIM_MAX_USD: v || null })} />
          </Field>
          <Field label={t("config.reviewer")} hint={t("config.reviewerHint")}>
            <form className="flex gap-2 md:w-96" onSubmit={(e) => { e.preventDefault(); save.mutate({ TEXCLAIM_REVIEWER: reviewer.trim() || null }); }}>
              <Input value={reviewer} onChange={(e) => setReviewer(e.target.value)} aria-label={t("config.reviewer")} data-testid="reviewer-name" />
              <Button type="submit" size="sm" variant="outline" disabled={reviewer === plain("TEXCLAIM_REVIEWER") || save.isPending}><Save />{t("app.save")}</Button>
            </form>
          </Field>
          <p className="pt-3 text-xs text-muted-foreground">{t("config.projectOverride")}</p>
        </CardContent>
      </Card>
    </div>
  );
}

function BudgetInput({ value, onSave }: { value: string; onSave: (v: string) => void }) {
  const { t } = useTranslation();
  const [v, setV] = React.useState(value);
  React.useEffect(() => setV(value), [value]);
  return (
    <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); onSave(v); }}>
      <Input type="number" min={0} max={1000} step={0.5} className="w-40" value={v} placeholder="5" onChange={(e) => setV(e.target.value)} aria-label={t("settings.budget")} />
      <Button type="submit" size="sm" variant="outline" disabled={v === value}><Save />{t("app.save")}</Button>
    </form>
  );
}
