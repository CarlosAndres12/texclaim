import { Link, useSearchParams } from "react-router-dom";
import { useTranslation } from "react-i18next";
import { ArrowLeftRight } from "lucide-react";
import type { Finding, Report } from "@/lib/api";
import { cleanClaim } from "@/lib/utils";
import { Select } from "@/components/ui/select";

/** Multi-document projects (phase 30): the documents of a report, in reading order. */
export function reportDocuments(report?: Report | null): string[] {
  return (report?.documents?.documents ?? []).map((d) => d.document);
}

/** The document filter kept in the address (`?doc=`), so links can open a filtered view. */
export function useDocumentParam(): [string, (doc: string) => void] {
  const [params, setParams] = useSearchParams();
  const value = params.get("doc") ?? "";
  const set = (doc: string) => setParams((p) => { if (doc) p.set("doc", doc); else p.delete("doc"); p.delete("f"); return p; }, { replace: true });
  return [value, set];
}

export function DocumentFilter({ docs, value, onChange, className }: { docs: string[]; value: string; onChange: (v: string) => void; className?: string }) {
  const { t } = useTranslation();
  if (docs.length < 2) return null;
  return (
    <div className={className ?? "w-full"} data-testid="document-filter">
      <Select ariaLabel={t("multi.filter")} value={value || "__all"} onValueChange={(v) => onChange(v === "__all" ? "" : v)}
        options={[{ value: "__all", label: t("multi.all") }, ...docs.map((d) => ({ value: d, label: d }))]} />
    </div>
  );
}

/** Contradictions across documents: two documents stating different values for one thing,
 * found in code (no model). Each shows both locations. */
export function Contradictions({ pid, findings, doc }: { pid: string; findings: Finding[]; doc: string }) {
  const { t } = useTranslation();
  const items = findings.filter((f) => f.kind === "contradiction" && !f.suppressed
    && (!doc || f.document === doc || f.other?.document === doc));
  if (!items.length) return null;
  const where = (file: string, line: number | null | undefined) => (
    <Link to={`/projects/${pid}/document?line=${line ?? 1}&file=${encodeURIComponent(file)}`} className="font-mono text-[11px] text-muted-foreground hover:underline">{file}:{line}</Link>
  );
  return (
    <section className="rounded-lg border bg-card" data-testid="contradictions" aria-label={t("multi.contradictions")}>
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 border-b px-4 py-2.5">
        <h3 className="flex items-center gap-2 text-sm font-semibold"><ArrowLeftRight className="size-4 text-contradicted" />{t("multi.contradictions")}</h3>
        <span className="text-xs text-muted-foreground tabular-nums">{t("multi.contraCount", { count: items.length })}</span>
        <p className="w-full text-xs text-muted-foreground">{t("multi.contradictionsHint")}</p>
      </div>
      <ul className="divide-y">
        {items.map((f) => (
          <li key={f.id} className="grid gap-3 px-4 py-3 md:grid-cols-2" data-testid="contradiction" data-id={f.id}>
            <div className="min-w-0 space-y-1">
              <p className="font-serif text-[15px] leading-snug">{cleanClaim(f.claim_text || f.claim_latex)}</p>
              {where(f.file, f.line)}
            </div>
            <div className="min-w-0 space-y-1 md:border-l md:pl-3">
              <p className="font-serif text-[15px] leading-snug">{cleanClaim(f.other?.claim_text || f.other?.claim_latex || "")}</p>
              {f.other && where(f.other.file, f.other.line)}
            </div>
            {f.detail && <p className="text-xs text-contradicted md:col-span-2" data-testid="contradiction-detail">{f.detail}</p>}
          </li>
        ))}
      </ul>
    </section>
  );
}
