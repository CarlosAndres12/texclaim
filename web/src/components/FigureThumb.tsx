import { useTranslation } from "react-i18next";
import { ImageOff } from "lucide-react";
import { urls, type FigureInfo } from "@/lib/api";
import { cn } from "@/lib/utils";

/** "Figure 3" (or "Figure" when the figure has no number). */
export function useFigureName() {
  const { t } = useTranslation();
  return (fig: Pick<FigureInfo, "number">) => (fig.number ? t("figures.name", { n: fig.number }) : t("figures.unnamed"));
}

/** A figure of the manuscript as it was sent to the model: the rendered image and its caption,
 * or why it could not be rendered. `size`: thumb (a card) or full (the right-hand pane). */
export function FigureThumb({ pid, fig, size = "thumb", className }: {
  pid: string; fig: FigureInfo; size?: "thumb" | "full"; className?: string;
}) {
  const { t } = useTranslation();
  const name = useFigureName()(fig);
  return (
    <figure className={cn("space-y-1.5", className)} data-testid="figure-thumb">
      {fig.image ? (
        <a href={urls.figure(pid, fig.image)} target="_blank" rel="noreferrer" className="block w-fit">
          <img src={urls.figure(pid, fig.image)} alt={name} loading="lazy"
            className={cn("rounded-sm border bg-white object-contain", size === "thumb" ? "max-h-44 max-w-full" : "max-h-[70vh] w-full")} />
        </a>
      ) : (
        <div className="flex items-start gap-2 rounded-sm border border-dashed px-3 py-2 text-xs text-muted-foreground" data-testid="figure-not-rendered">
          <ImageOff className="mt-0.5 size-4 shrink-0" />
          <span>{t("figures.notRendered")}{fig.reason ? `: ${fig.reason}` : ""}</span>
        </div>
      )}
      <figcaption className="text-xs text-muted-foreground">
        <span className="font-semibold text-ink-2">{name}</span>
        {fig.caption ? ` · ${fig.caption}` : ""}
        <span className="ml-1 font-mono">({fig.file}:{fig.line})</span>
      </figcaption>
    </figure>
  );
}
