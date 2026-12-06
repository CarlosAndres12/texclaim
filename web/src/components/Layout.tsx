import * as React from "react";
import { Link, NavLink, Outlet, useMatch } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { useQuery } from "@tanstack/react-query";
import { CircleHelp, KeyRound, Languages, Monitor, Moon, Settings, Sun } from "lucide-react";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger,
} from "@/components/ui/dropdown";
import { Tooltip } from "@/components/ui/misc";

type Theme = "light" | "dark" | "system";

function applyTheme(t: Theme) {
  const dark = t === "dark" || (t === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.classList.toggle("dark", dark);
}

export function useTheme() {
  const [theme, setTheme] = React.useState<Theme>(() => (localStorage.getItem("texclaim-theme") as Theme) || "system");
  React.useEffect(() => {
    if (theme === "system") localStorage.removeItem("texclaim-theme");
    else localStorage.setItem("texclaim-theme", theme);
    applyTheme(theme);
  }, [theme]);
  return [theme, setTheme] as const;
}

function LanguageSwitch() {
  const { t, i18n } = useTranslation();
  const lang = i18n.resolvedLanguage === "es" ? "es" : "en";
  return (
    <div className="flex items-center gap-0.5 text-muted-foreground" role="group" aria-label={t("app.language")}>
      <Languages className="mr-1 hidden size-4 opacity-70 sm:block" aria-hidden />
      {(["en", "es"] as const).map((l) => (
        <button
          key={l}
          onClick={() => i18n.changeLanguage(l)}
          aria-pressed={lang === l}
          data-testid={`lang-${l}`}
          className={cn(
            "rounded-sm px-1.5 py-0.5 text-xs font-semibold tracking-[0.06em] uppercase transition-colors cursor-pointer",
            lang === l ? "text-foreground underline decoration-2 underline-offset-[5px]" : "hover:text-foreground",
          )}
        >
          {l}
        </button>
      ))}
    </div>
  );
}

function ThemeMenu() {
  const { t } = useTranslation();
  const [theme, setTheme] = useTheme();
  const Icon = theme === "dark" ? Moon : theme === "light" ? Sun : Monitor;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon" aria-label={t("app.theme")}><Icon /></Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuItem onSelect={() => setTheme("light")}><Sun />{t("app.light")}</DropdownMenuItem>
        <DropdownMenuItem onSelect={() => setTheme("dark")}><Moon />{t("app.dark")}</DropdownMenuItem>
        <DropdownMenuItem onSelect={() => setTheme("system")}><Monitor />{t("app.system")}</DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function HealthMenu() {
  const { t } = useTranslation();
  const { data } = useQuery({ queryKey: ["health"], queryFn: api.health, staleTime: 60_000 });
  // Inside a project, the badge names the model that project will use
  const pid = useMatch("/projects/:id/*")?.params.id;
  const { data: project } = useQuery({ queryKey: ["project", pid], queryFn: () => api.project(pid!), enabled: !!pid, retry: false });
  if (!data) return null;
  // Resolved by the server like a run would (project setting > .env > paper config > global config)
  const projectModel = pid && project ? (project.effective_model ?? project.settings.model) : null;
  const model = projectModel || data.default_model;
  const configured = Object.entries(data.keys).filter(([, v]) => v);
  return (
    <DropdownMenu>
      <Tooltip content={t("status.keys")}>
        <DropdownMenuTrigger asChild>
          <Button variant="ghost" size="sm" className="hidden md:inline-flex" data-testid="health">
            <span className={cn("size-1.5 rounded-full", model ? "bg-supported" : "bg-partial")} />
            <span className="max-w-72 truncate text-xs font-normal text-muted-foreground" data-testid="header-model">
              {projectModel ? t("status.projectModel", { model: projectModel }) : model ? t("status.modelReady", { model }) : t("status.noModel")}
            </span>
          </Button>
        </DropdownMenuTrigger>
      </Tooltip>
      <DropdownMenuContent align="end" className="w-72">
        <DropdownMenuLabel className="flex items-center gap-2"><KeyRound className="size-3.5" />{t("status.keys")}</DropdownMenuLabel>
        {[...configured.map(([k]) => [k, true] as const), ["OpenAlex", data.openalex_key] as const, ["Asta", data.asta_key] as const].map(([k, ok]) => (
          <div key={k} className="flex items-center justify-between px-2 py-1 text-sm">
            <span className="capitalize">{k}</span>
            <span className={cn("text-xs", ok ? "text-supported" : "text-muted-foreground")}>{ok ? t("status.keyOk") : t("status.keyMissing")}</span>
          </div>
        ))}
        {!data.pandoc && (<><DropdownMenuSeparator /><p className="px-2 py-1 text-xs text-partial">{t("status.pandocMissing")}</p></>)}
        <DropdownMenuSeparator />
        <DropdownMenuItem asChild><Link to="/settings"><KeyRound />{t("config.manage")}</Link></DropdownMenuItem>
        <p className="px-2 py-1 text-[11px] text-muted-foreground">texclaim {data.version}</p>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export function Layout() {
  const { t } = useTranslation();
  const nav = ({ isActive }: { isActive: boolean }) =>
    cn("relative flex h-14 items-center px-0.5 text-sm font-medium transition-colors after:absolute after:inset-x-0 after:bottom-0 after:h-0.5", isActive ? "text-foreground after:bg-foreground" : "text-muted-foreground hover:text-foreground");
  return (
    <div className="flex min-h-full flex-col">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:z-50 focus:rounded-md focus:bg-primary focus:px-3 focus:py-2 focus:text-primary-foreground">{t("app.skipToContent")}</a>
      <header className="sticky top-0 z-40 border-b bg-background/92 backdrop-blur-sm">
        <div className="mx-auto flex h-14 max-w-[1600px] items-center gap-2 px-3 sm:gap-4 sm:px-6">
          <Link to="/" className="mr-2 flex items-baseline gap-0.5 font-serif text-[19px] font-semibold tracking-[-0.02em]" aria-label="texclaim">
            <span>tex</span><span className="italic">claim</span><span aria-hidden className="ml-0.5 -translate-y-1.5 text-[13px] font-bold text-pencil">✓</span>
          </Link>
          <nav className="flex items-center gap-5">
            <NavLink to="/" end className={nav}>{t("app.projects")}</NavLink>
            <NavLink to="/settings" className={nav} aria-label={t("app.settings")} data-testid="nav-settings"><span className="flex items-center gap-1.5"><Settings className="size-4" /><span className="hidden sm:inline">{t("app.settings")}</span></span></NavLink>
            <NavLink to="/help" className={nav} aria-label={t("app.help")}><span className="flex items-center gap-1.5"><CircleHelp className="size-4" /><span className="hidden sm:inline">{t("app.help")}</span></span></NavLink>
          </nav>
          <div className="ml-auto flex items-center gap-2">
            <HealthMenu />
            <LanguageSwitch />
            <ThemeMenu />
          </div>
        </div>
      </header>
      <main id="main" className="mx-auto w-full max-w-[1600px] min-w-0 flex-1 px-3 py-6 sm:px-6">
        <Outlet />
      </main>
    </div>
  );
}
