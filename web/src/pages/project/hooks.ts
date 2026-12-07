import { useQuery } from "@tanstack/react-query";
import { api, ApiError } from "@/lib/api";
import { setCorpusLabel } from "@/lib/utils";

export function useReport(pid: string, enabled = true) {
  // Unchecked projects have no report: do not ask (avoids 404s)
  return useQuery({
    queryKey: ["report", pid],
    queryFn: async () => {
      const r = await api.report(pid);
      // a multi-document project without folders: `@corpus` checks read the other documents
      setCorpusLabel(r.documents && !r.corpus ? "multi.otherDocs" : "folder.key");
      return r;
    },
    enabled,
    retry: (n, e) => !(e instanceof ApiError && e.status === 404) && n < 1,
  });
}

export function useOutline(pid: string) {
  return useQuery({ queryKey: ["outline", pid], queryFn: () => api.outline(pid), retry: false, staleTime: 30_000 });
}

export const isNotFound = (e: unknown) => e instanceof ApiError && e.status === 404;
