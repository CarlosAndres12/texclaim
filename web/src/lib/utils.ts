import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";
import type { Verdict } from "./api";
import i18n from "./i18n";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export const VERDICTS: Verdict[] = [
  "CONTRADICTED",
  "PARTIALLY_SUPPORTED",
  "NOT_FOUND",
  "UNCHECKABLE",
  "SUPPORTED",
];

export const VERDICT_COLOR: Record<Verdict, string> = {
  SUPPORTED: "var(--supported)",
  PARTIALLY_SUPPORTED: "var(--partial)",
  CONTRADICTED: "var(--contradicted)",
  NOT_FOUND: "var(--notfound)",
  UNCHECKABLE: "var(--uncheckable)",
};

/** Concrete colours for canvas/WebGL (CSS variables do not work there). */
export const VERDICT_HEX: Record<Verdict | "PENDING", string> = {
  SUPPORTED: "#3f7d55",
  PARTIALLY_SUPPORTED: "#b87816",
  CONTRADICTED: "#c0392b",
  NOT_FOUND: "#6a5ea6",
  UNCHECKABLE: "#958e7b",
  PENDING: "#c9c1ad",
};

export function formatCost(usd: number | null | undefined) {
  if (usd == null) return "-";
  if (usd === 0) return "$0";
  if (usd < 0.01) return `$${usd.toFixed(4)}`;
  return `$${usd.toFixed(2)}`;
}

export function formatDate(iso: string | number | null | undefined, lang: string) {
  if (iso == null) return "-";
  const d = typeof iso === "number" ? new Date(iso * 1000) : new Date(iso);
  if (Number.isNaN(d.getTime())) return "-";
  return d.toLocaleString(lang === "es" ? "es-CO" : "en-US", {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

/** Strip pandoc-style citation markers for display. */
export function cleanClaim(text: string) {
  return text.replace(/\s*\[@[^\]]*(\]|$)/g, "").trim();
}

/** Bib key as the author knows it: "@self" is the manuscript, "ref3" a numbered reference [3]. */
let corpusLabel = "folder.key";
/** How `@corpus` is named: the folders, or the other documents of a multi-document project. */
export function setCorpusLabel(key: string) {
  corpusLabel = key;
}

export function displayKey(key: string | undefined | null, selfLabel: string) {
  if (!key) return "";
  if (key === "@self") return selfLabel;
  if (key === "@doc") return i18n.t("against.key");
  if (key === "@corpus") return i18n.t(corpusLabel);
  if (key === "@quote") return i18n.t("quotes.key");
  if (key.startsWith("@att-")) return i18n.t("quotes.attKey");
  const m = key.match(/^ref(\d+)$/);
  return m ? `[${m[1]}]` : key;
}

const LIGATURES: Record<string, string> = { "ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st" };

/** Text extracted from a PDF, for reading: ligatures expanded, line-break hyphens joined, spacing tidied. */
export function cleanQuote(text: string) {
  return text
    .replace(/[ﬀ-ﬆ]/g, (c) => LIGATURES[c] ?? c)
    .replace(/­/g, "")                                   // soft hyphens
    .replace(/(\p{Ll})[-‐]\s*\n\s*(\p{Ll})/gu, "$1$2")        // "experi-\nment"
    .replace(/(\p{Ll})- (?!(?:and|or|to|y|o|e|und|et)\b)(\p{Ll}{2,})/gu, "$1$2") // "experi- ment", not "pre- and post-"
    .replace(/\s+([,.;:!?)\]])/g, "$1")
    .replace(/([([])\s+/g, "$1")
    .replace(/\s+/g, " ")
    .trim();
}

/** Copy text, also on plain http (no navigator.clipboard outside secure contexts). */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch { /* fall through */ }
  const before = document.activeElement as HTMLElement | null;
  const ta = document.createElement("textarea");
  ta.value = text;
  ta.setAttribute("readonly", "");
  ta.style.cssText = "position:fixed;top:0;left:0;opacity:0";
  // an open dialog takes the focus back from anything outside it, and then nothing is copied
  (before?.closest("[role=dialog]") ?? document.querySelector("[role=dialog]") ?? document.body).appendChild(ta);
  ta.focus({ preventScroll: true });
  ta.select();
  let ok = false;
  try { ok = document.activeElement === ta && document.execCommand("copy"); } catch { ok = false; }
  ta.remove();
  before?.focus({ preventScroll: true });
  return ok;
}
