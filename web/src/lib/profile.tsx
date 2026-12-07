import * as React from "react";
import { useTranslation } from "react-i18next";
import type { DocProfile, Verdict, VerdictLabel } from "@/lib/api";

/** The open project's document profile (PLAN_V4 §6.1): it decides the verdict labels
 * (compliance: Compliant / Gap; contract: Accurate / Misstated; others: the general words). */
const ProfileContext = React.createContext<DocProfile | null | undefined>(undefined);

export function ProfileProvider({ profile, children }: { profile: DocProfile | null | undefined; children: React.ReactNode }) {
  return <ProfileContext.Provider value={profile}>{children}</ProfileContext.Provider>;
}

export function useProfile(): DocProfile | null | undefined {
  return React.useContext(ProfileContext);
}

/** compliance | contract have their own labels; every other profile uses the general ones. */
export function labelSet(profile: DocProfile | null | undefined): "general" | "compliance" | "contract" {
  return profile === "compliance" || profile === "contract" ? profile : "general";
}

/** Name of a stored verdict in the open project's profile ("Compliant" for SUPPORTED). */
export function useVerdictName(): (v: Verdict | string, reason?: string | null) => string {
  const { t } = useTranslation();
  const set = labelSet(useProfile());
  return React.useCallback((v: Verdict | string, reason?: string | null) => {
    if (set === "general") return t(`verdict.${v}`);
    if (v === "UNCHECKABLE" && reason === "NOT_APPLICABLE") return t(`profileVerdict.${set}.not-applicable`);
    return t(`profileVerdict.${set}.${v}`);
  }, [t, set]);
}

/** Name of a verdict picker label (true, partly, …) in the open project's profile. */
export function useLabelName(): (l: VerdictLabel | "clear" | string) => string {
  const { t } = useTranslation();
  const set = labelSet(useProfile());
  return React.useCallback((l: VerdictLabel | "clear" | string) => {
    if (l === "clear" || set === "general") return l === "clear" ? t("verdicts.clear") : t(`verdicts.label.${l}`);
    return t(`profileVerdict.${set}.${l}`);
  }, [t, set]);
}

/** Picker labels shown in a profile: compliance and contract have no "Can't tell" (§2). */
export function shownLabels<T extends string>(labels: readonly T[], profile: DocProfile | null | undefined): T[] {
  return labelSet(profile) === "general" ? [...labels] : labels.filter((l) => l !== "cant-tell");
}
