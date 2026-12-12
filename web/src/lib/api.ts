export type Verdict =
  | "SUPPORTED"
  | "PARTIALLY_SUPPORTED"
  | "CONTRADICTED"
  | "NOT_FOUND"
  | "UNCHECKABLE";

export interface Health {
  version: string;
  default_model: string | null;
  model_configured: boolean;
  keys: Record<string, boolean>;
  openalex_key: boolean;
  asta_key: boolean;
  pandoc: boolean;
  suggested_models: string[];
  cli_agents?: string[];
}

export interface GlobalConfig {
  file: string;
  secrets: Record<string, { label: string; set: boolean; from_environment: boolean }>;
  settings: Record<string, { label: string; value: string }>;
  cli_agents: { name: string; installed: boolean }[];
  suggested_models: string[];
  /** Models whose link checks pass verdicts on (the measured list) */
  measured_models?: string[];
  defaults: {
    source_order: string[];
    evidence_strategy: string;
    full_text_max_tokens: number;
    passage_budget_tokens: number;
    concurrency: number;
    openalex_max_usd: number;
    arxiv_max_downloads: number;
    pdf_dirs: string[];
    internal_max_claims: number;
    screening: string;
    links_detect: string;
    evidence_links: string;
    links_verify?: string;
    links_verify_checks?: number;
    links_verify_tiebreak?: boolean;
    links_auto_cascade?: string;
    figures_enabled?: boolean;
  };
  /** the model that reads figures by default, or why none does */
  vision?: { model: string | null; why: string };
}

export interface TestResult {
  ok: boolean;
  seconds: number;
  reply?: string;
  error?: string;
}

export interface LocalProbe {
  ok: boolean;
  base: string;
  models: string[];
  context_window?: number | null;
  error?: string;
}

export interface AgentModels {
  agent: string;
  installed: boolean;
  /** cli: the CLI's own listing; cache: Codex's cached catalog; curated: texclaim's short list */
  source: "cli" | "cache" | "curated";
  error: string | null;
  models: { id: string; label: string }[];
}

export interface WebSettings {
  model: string | null;
  claim_scope: "auto" | "sentence" | "two" | "paragraph";
  report_language: "auto" | "en" | "es";
  internal_enabled: boolean;
  internal_sections: string[];
  max_usd: number;
  main: string | null;
  offline: boolean;
  evidence_strategy?: string | null;
  full_text_max_tokens?: number | null;
  passage_budget_tokens?: number | null;
  concurrency?: number | null;
  source_order?: string[] | null;
  openalex_max_usd?: number | null;
  arxiv_max_downloads?: number | null;
  pdf_dirs?: string[] | null;
  extra_cite_commands?: string[] | null;
  internal_max_claims?: number | null;
  screening?: string | null;
  links_detect?: string | null;
  evidence_links?: string | null;
  links_verify?: string | null;
  links_verify_model?: string | null;
  links_verify_checks?: number | null;
  /** one model per check, by position (check 1, check 2, tie-break or check 3); null = default */
  links_verify_models?: (string | null)[] | null;
  /** two checks that disagree (one link, one none) are decided by a third check */
  links_verify_tiebreak?: boolean | null;
  /** confirmed (default): automatic links wait for you; checked: verified links cascade */
  links_auto_cascade?: "confirmed" | "checked" | null;
  cascade_recheck?: "ask" | "auto" | "never" | null;
  /** the model that reads figures; null = the main model when it can; "none" = off */
  vision_model?: string | null;
  fix_model?: string | null;
  fix_effort?: "low" | "medium" | "high" | "xhigh" | "max" | null;
  figures_enabled?: boolean | null;
  watch?: boolean;
  /** what kind of document (null = auto: decided once on the first check, then kept) */
  profile?: DocProfile | null;
  /** claim types checked outside the academic profile (null = the profile's defaults) */
  claim_types?: ClaimType[] | null;
  /** a file of the project every statement is checked against (null = off) */
  against?: string | null;
  web_fetch?: "auto" | "on" | "off" | null;
  link_folders?: Record<string, string> | null;
  /** folders of documents the statements are checked against (phase 27) */
  corpus_folders?: CorpusFolderSetting[] | null;
  corpus_uncited?: boolean | null;
  allowed_providers?: string[] | null;
  tool_cli_consent?: boolean | null;
  /** multi-document projects (phase 30): ["all"] or a list of documents; null = one manuscript */
  documents?: string[] | null;
}

export const DOC_PROFILES = ["academic", "report", "compliance", "contract", "news", "statistics"] as const;
export type DocProfile = (typeof DOC_PROFILES)[number];
export const CLAIM_TYPES = ["fact", "number", "date", "quote", "entity", "definition", "obligation", "procedure", "opinion"] as const;
export type ClaimType = (typeof CLAIM_TYPES)[number];

/** GET /api/projects/{id}/profile */
export interface ProfileInfo {
  profile: DocProfile | null;
  how: "auto" | "set" | null;
  reason: string | null;
  setting: DocProfile | "auto";
  effective: DocProfile | null;
  label_set: "general" | "compliance" | "contract";
  claim_types: ClaimType[];
  default_types: ClaimType[];
}

/** A figure of the manuscript (PLAN_V4 §15.2) */
export interface FigureInfo {
  key: string;
  label: string | null;
  number: string;
  caption: string;
  kind: string;
  file: string;
  line: number;
  status: "FULL_TEXT" | "FIGURE_NOT_RENDERED" | "UNUSED" | string;
  reason: string;
  png_sha?: string | null;
  image: string | null;
  used?: boolean;
  checks?: number;
}

export interface Summary {
  verdicts: Partial<Record<Verdict, number>>;
  finding_verdicts?: Partial<Record<Verdict, number>>;
  internal: Partial<Record<Verdict, number>>;
  findings: number;
  units: number;
  claims: number;
  cost: number;
  models: string[];
  finished: string | null;
  sources: { full_text: number; abstract_only: number; none: number };
}

export interface JobSnapshot {
  project_id: string;
  kind: string;
  state: "running" | "done" | "failed" | "cancelled" | "idle";
  total: number;
  done: number;
  cost: number;
  error: string | null;
  started: number;
  events: number;
}

export interface BibCorrection {
  bib_key: string;
  bib_file: string | null;
  line: number | null;
  source: string;
  fields: Record<string, [string | null, string]>;
  bibtex: string;
}

export interface Project {
  id: string;
  name: string;
  created: string;
  folder: string;
  external: boolean;
  settings: WebSettings;
  last_run: (Record<string, unknown> & { status?: string; finished?: number }) | null;
  summary: Summary | null;
  running?: boolean;
  job?: JobSnapshot | null;
  has_graph?: boolean;
  /** The model a run of this project would use: project setting > environment/.env > paper config > global config */
  effective_model?: string | null;
  /** the document profile: the setting, else the decision stored on the first check */
  profile?: DocProfile | null;
}

export interface Quote {
  block_id: string;
  page: number | null;
  page_label?: string | null;
  text: string;
  score: number;
  section?: string | null;
  char_start: number;
  char_end: number;
  /** a passage from a folder document (phase 27): its provenance */
  doc?: QuoteDoc | null;
  timestamp?: string | null;
  cell?: string | null;
}

export interface QuoteDoc {
  folder: string;
  path: string;
  ref: string;
  file_sha256: string;
  date?: string | null;
  title?: string | null;
  indexed_at?: string | null;
}

export interface CorpusFolderSetting { path: string; privacy: "confidential" | "public" }

export interface CorpusDocument {
  ref: string;
  folder: string;
  path: string;
  title: string;
  format: string;
  pages: number;
  date: string | null;
  version: string | null;
  amendment: boolean;
  authoritative: boolean;
  exclude: boolean;
  supersedes: string[];
  superseded_by: string | null;
  amends: string[];
  how: Record<string, string>;
  used: boolean;
  duplicate_of?: number | null;
  indexed_at: string;
  /** in a report's corpus.documents: what its checks found */
  checks?: number; supports?: number; partial?: number; contradicts?: number; not_found?: number;
}

export interface CorpusFolder {
  path: string;
  privacy?: "confidential" | "public";
  indexed: boolean;
  root?: string;
  index?: string;
  index_bytes?: number;
  indexed_at?: string | null;
  files?: number;
  documents?: number;
  unreadable_files?: number;
  unreadable?: { path: string; status: string; reason: string }[];
  error?: string;
}

export interface CorpusInfo {
  folders: CorpusFolder[];
  documents: CorpusDocument[];
  coverage: { files?: number; unreadable_files?: number; documents?: number; unreadable_documents?: number };
  ties: { key: string; candidates: string[] }[];
  stores_text: boolean;
  allowed_providers: string[];
  tool_cli_consent: boolean;
  privacy_notice?: string[];
  privacy_error?: string;
  error?: string;
}

export interface DocViewItem {
  id: string; claim_key?: string; file: string; line: number; claim_text: string; verdict: Verdict;
  quotes: Quote[]; evidence_changed?: { ref: string; why: string } | null;
}
export interface DocView {
  document: Partial<CorpusDocument> & { ref: string };
  supports: DocViewItem[]; partial: DocViewItem[]; contradicts: DocViewItem[]; not_found: DocViewItem[]; other: DocViewItem[];
}

export interface Unit {
  id: string;
  unit_key: string;
  file: string;
  line: number;
  line_end: number;
  section: string | null;
  unit_kind: string;
  bib_key: string;
  cite_command: string;
  claim_latex: string;
  claim_text: string;
  claim_origin: "cited" | "internal";
  role: "" | "abstract" | "conclusion";
  verdict: Verdict;
  reason_code: string;
  origin: string;
  evidence_scope: string;
  citation_function: string | null;
  claim_scope: string | null;
  analysis: string | null;
  what_is_wrong: string | null;
  what_source_says: string | null;
  suggested_fix: string | null;
  confidence: string | null;
  needs_review: boolean;
  model: string | null;
  source_provider: string | null;
  source_version: string | null;
  quotes: Quote[];
  suppressed: boolean;
  suppression_reason?: string | null;
  suppression_source?: "file" | "pragma" | null;
  claim_hash?: string;
  review?: Review | null;
  /** Report schema 2: the claim this unit belongs to, and a person's verdict on it */
  claim_key?: string;
  effective_verdict?: Verdict;
  human_verdict?: HumanVerdict | null;
  verdict_source?: "human" | "model";
  /** multi-document projects: the statement's document, and for a check against the other
   * documents the statement of another document its quote holds */
  document?: string;
  other_location?: DocLocation | null;
  /** A `@self` Not found that this outside source (table, folder, cited work) covers: no finding */
  covered_by?: string | null;
  /** set when the unit checks a statement against a figure of the manuscript */
  figure?: FigureInfo;
  /** the statement's figures looked up in tables (CSV, XLSX, ODS, PC-Axis, manuscript tables) */
  table_lookup?: TableLookup | null;
  /** a `@quote` unit: each quotation with what the transcripts show (phase 28) */
  quote_check?: QuoteCheck[] | null;
  /** a unit an attribution resolved to: the phrase and the source it names */
  attribution?: { phrase: string; status?: string | null; label?: string | null; kind?: string | null; target?: string | null } | null;
}

export type QuoteStatus = "verbatim" | "wrong_speaker" | "unmapped" | "context" | "near" | "translated" | "not_in_transcript" | "none" | "no_speaker";

export interface TranscriptLine {
  timestamp?: string | null;
  label?: string | null;
  person?: string | null;
  text: string;
  match?: boolean;
}

export interface QuoteCheck {
  quote: string;
  speaker: string;
  status: QuoteStatus;
  partial?: boolean;
  language?: string;
  transcript?: string | null;
  name?: string | null;
  label?: string | null;
  person?: string | null;
  timestamp?: string | null;
  said?: string | null;
  diff_text?: string | null;
  diff?: { op: string; said: string; quoted: string }[];
  context?: string | null;
  excerpt?: TranscriptLine[];
  candidates?: (TranscriptLine & { name?: string; transcript?: string })[];
  others?: { label: string; person?: string | null; timestamp?: string | null; name: string }[];
}

export interface AttributionTarget { target: string; kind: string; label: string; date?: string | null; score?: number }

export interface AttributionItem {
  claim_key: string;
  file: string;
  line: number;
  text: string;
  phrase: string;
  status: "resolved" | "cited_here" | "tie" | "unresolved" | "yours" | "none_by_you";
  target?: string | null;
  label?: string | null;
  kind?: string | null;
  score?: number | null;
  candidates?: AttributionTarget[];
  key?: string | null;
  verdict?: Verdict | null;
  reason_code?: string | null;
  unit_id?: string | null;
}

export interface QuoteItem {
  claim_key: string;
  file: string;
  line: number;
  quote: string;
  speaker: string;
  status: QuoteStatus;
  transcript?: string | null;
  name?: string | null;
  label?: string | null;
  person?: string | null;
  timestamp?: string | null;
  verdict?: Verdict | null;
  reason_code?: string | null;
  unit_id?: string | null;
}

export interface SpeakerRow {
  transcript: string;
  name: string;
  label: string;
  person: string | null;
  set_by_you: boolean;
  turns: number;
  first?: string | null;
  language?: string;
}

export interface AttributionsInfo {
  items: AttributionItem[];
  quotes: QuoteItem[];
  transcripts: { ref: string; name: string; language: string; turns: number }[];
  speakers: SpeakerRow[];
  targets: AttributionTarget[];
  map: Record<string, { target: string; phrase: string }>;
  speaker_map: Record<string, Record<string, string>>;
}

export interface TableCell {
  source: string;
  sheet: string;
  /** "sheet!C12" */
  cell: string;
  value: string;
  labels: string[];
  what?: string;
  doc?: { ref?: string; path?: string; manuscript?: boolean } | null;
}

export interface TableFigure {
  text: string;
  value: string;
  unit: string;
  measure: "level" | "abs_change" | "pct_change" | "ratio";
  status: "ok" | "wrong" | "ambiguous" | "none" | "unparsed";
  stated: number | null;
  computed: number | null;
  note: string;
  why: string | null;
  cells: TableCell[];
}

export interface TableLookup {
  status: "resolved" | "ambiguous" | "none" | "no_figures" | "extraction_failed";
  verdict: Verdict | null;
  extraction?: string;
  figures?: TableFigure[];
  candidates?: string[];
}

export type VerdictLabel = "true" | "partly" | "false" | "not-supported" | "cant-tell" | "not-applicable";
export const VERDICT_LABELS: VerdictLabel[] = ["true", "partly", "false", "not-supported", "cant-tell", "not-applicable"];
/** The stored verdict each label stands for (for the colour of the picker). */
export const LABEL_VERDICT: Record<VerdictLabel, Verdict> = {
  true: "SUPPORTED", partly: "PARTIALLY_SUPPORTED", false: "CONTRADICTED",
  "not-supported": "NOT_FOUND", "cant-tell": "UNCHECKABLE", "not-applicable": "UNCHECKABLE",
};

export interface HumanVerdict {
  verdict: Verdict;
  label: VerdictLabel;
  reason: string | null;
  scope: "claim" | "source";
  source: string | null;
  note: string | null;
  evidence: { doc?: string; page?: string } | null;
  by: string | null;
  at: string | null;
  carried: { from: string; old_text: string; reason: string } | null;
}

export interface ClaimRow {
  key: string;
  ordinal: number;
  text: string;
  claim_latex: string;
  file: string;
  line: number;
  line_end: number;
  section: string;
  role: "" | "abstract" | "conclusion";
  origin: "cited" | "internal" | "uncited";
  unit_kind: string;
  /** multi-document projects: the document the statement belongs to */
  document?: string;
  keys: string[];
  units: string[];
  own_verdict: Verdict | null;
  own_reason: string | null;
  human: HumanVerdict | null;
  source_verdicts: Record<string, HumanVerdict>;
  effective_verdict: Verdict | null;
  verdict_source: "human" | "model" | "cascade" | null;
  premises?: string[];
  dependents?: string[];
  link_notes?: string[];
  /** set by you: fact, result, assumption, definition, opinion, forecast, obligation, procedure */
  kind?: ClaimKind | null;
  /** outside the academic profile: the type texclaim detected (your kind replaces it) */
  claim_type?: ClaimType | null;
  label?: string;
  /** the premises that cap this claim; `binding` ones decide its verdict */
  because?: { premise: string; kind: string; value: Verdict | null; cap: Verdict | null; binding: boolean }[];
  root?: string[];
  /** chains of claim keys from this claim to a root: [[L90, L88, L52]] */
  chain?: string[][];
  /** "L90 ← L88 ← L52 (False, set by you)" */
  chain_text?: string[];
  notes?: { code: string; about: string[] }[];
  recheck?: boolean;
  recheck_person?: boolean;
}

export const CLAIM_KINDS = ["fact", "result", "assumption", "definition", "opinion", "forecast", "obligation", "procedure", "number", "date", "quote", "entity"] as const;
export type ClaimKind = (typeof CLAIM_KINDS)[number];

/** Re-checks the cascade offers after a change, with a cost estimate (PLAN_V4 R14). */
export interface RecheckEstimate {
  count: number;
  person: number;
  keys: string[];
  input_tokens: number;
  cost_usd: number | null;
  billing: "api" | "subscription" | "local" | "demo" | "unknown";
  model: string | null;
  setting: "ask" | "auto" | "never";
}

export interface CascadePreview {
  claim: string;
  label: string;
  count: number;
  affected: { key: string; label: string; text: string; before: Verdict | null; after: Verdict | null }[];
  offers: number;
  offers_before: number;
  /** Statements linked by a suggested link or one the checks did not confirm: not affected
   * until the person confirms the link (PLAN_LINKS C3). */
  may_rest?: MayRest[];
}

export interface MayRest {
  key: string;
  label: string;
  text: string;
  premise: string;
  premise_label: string;
  kind: LinkKind;
  status: "suggested" | "rejected";
  outcome: LinkChecks["outcome"] | null;
}

/** What "Check links" would do now (GET /links/estimate; no model calls). */
export interface LinksEstimate {
  links: number;
  checks: number;
  cached: number;
  calls: number;
  cost_usd: number | null;
  billing: RecheckEstimate["billing"];
  model: string | null;
  usable: boolean;
  minutes: number;
  agent: string | null;
  measured: boolean;
}

export interface StaleInfo {
  files_changed: string[];
  claims_changed: number;
  claims_removed: number;
  running?: boolean;
}

export interface WatchStatus {
  state: "off" | "watching" | "budget" | "error";
  enabled: boolean;
  available: boolean;
  spent?: number;
  runs?: number;
  error?: string;
}

export type LinkAction = "add" | "confirm" | "reject" | "clear" | "kind" | "reverse";
export type LinkKind = "repeats" | "restates" | "derives" | "basis";
export const LINK_KINDS: Exclude<LinkKind, "basis">[] = ["derives", "restates", "repeats"];

/** One blind check of an automatic link: did the dependent rest on the premise? */
export interface LinkCheck {
  direction: "forward" | "reverse" | "none";
  kind: Exclude<LinkKind, "basis"> | null;
  reason: string;
  confidence: "high" | "medium" | "low";
  framing: string;
  model: string;
  /** the answer said the statement rests on the other but claims more than it shows */
  overstates?: boolean;
  /** this check was the tie-break of two checks that disagreed */
  tiebreak?: boolean;
}

/** The checks of a link: verified (all agree), rejected (all say no link), split, reversed,
 * incomplete (not checked yet). */
export interface LinkChecks {
  outcome: "verified" | "rejected" | "split" | "reversed" | "incomplete";
  items: (LinkCheck | null)[];
  /** verified, but a check model is not on the measured list: the link stays suggested */
  unmeasured?: boolean;
  /** verified by 2 of 3 checks: the tie-break decided between two that disagreed */
  tiebreak?: boolean;
  /** a note only (never cascades): the dependent claims more than the premise shows */
  overstates_premise?: boolean;
}

/** `dependent` rests on `premise` (PLAN_V4 §4). */
export interface ClaimLink {
  id: string;
  dependent: string;
  premise: string;
  kind: LinkKind;
  status: "active" | "suggested" | "rejected";
  origin: "auto" | "human";
  method: "duplicate" | "evidence" | "cue" | "model" | "human";
  group: string | null;
  detail: { quote?: string; cue?: string; numbers?: string[]; verdict?: Verdict; methods?: string[] };
  note: string | null;
  by: string | null;
  carried: { from: string } | null;
  checks?: LinkChecks | null;
  human?: "added" | "confirmed" | "kind";
  dependent_at: { file?: string; line?: number; text?: string };
  premise_at: { file?: string; line?: number; text?: string };
  /** multi-document projects: the link joins statements of two documents */
  cross_document?: boolean;
  dependent_document?: string;
  premise_document?: string;
}

export interface LinkChange {
  link: ClaimLink | null;
  previous: { status: "active" | "rejected" | "kind"; kind?: LinkKind; group?: string | null; note?: string } | null;
  previous_all?: { target: string; previous: LinkChange["previous"] }[];
  warning: string | null;
  target: string;
  cascade?: RecheckEstimate | null;
  started?: boolean;
}

export interface Placement {
  target: string;
  claim: string;
  scope: "claim" | "source";
  source: string | null;
  status: "carried" | "suggested" | "orphaned";
  candidate: string | null;
  reason: string;
  score: number;
  default_action: "confirm" | "attach" | "delete";
  old_text: string;
  new_text: string;
  verdict: Verdict;
  label: VerdictLabel;
  note: string | null;
  file: string | null;
  line: number | null;
}

export interface VerdictChange {
  claim: string;
  target: string;
  previous: { label: VerdictLabel; note?: string; evidence?: { doc?: string; page?: string } } | null;
  record: { label: VerdictLabel } | null;
  cascade?: RecheckEstimate | null;
  started?: boolean;
}

/** The verdict a unit stands for: a person's when set, else the model's. */
export const shownVerdict = (u: { verdict: Verdict; effective_verdict?: Verdict }) => u.effective_verdict ?? u.verdict;

export type ReviewStatus = "open" | "accepted" | "dismissed" | "fixed";
export interface Review { status: ReviewStatus; note: string; updated: string }

export interface Changes {
  previous_run: string | null;
  previous_finished: string | null;
  new: string[];
  persisting: string[];
  resolved: { claim_text: string; bib_key: string; file: string; line: number; verdict_before: Verdict; verdict_now: Verdict | null; how: "verdict" | "rewritten" }[];
}

export interface DocLocation { document: string; file: string; line: number | null; claim_key: string | null; claim_text?: string; claim_latex?: string }

export interface Finding extends Partial<Unit> {
  id: string;
  kind: "unit" | "claim" | "human" | "cascade" | "contradiction";
  file: string;
  line: number;
  claim_latex: string;
  detail?: string;
  flag?: string;
  /** kind contradiction (phase 30): two documents state different values for one thing */
  code?: string;
  other?: DocLocation;
  values?: { unit: string; here: string[]; there: string[] };
}

/** One document of a multi-document project, with its counts (report `documents`). */
export interface DocumentRow {
  document: string;
  statements: number;
  checked: number;
  checks: number;
  findings: number;
  finding_verdicts: Partial<Record<Verdict, number>>;
  contradictions: number;
}

export interface DocumentsInfo {
  choice: string[] | null;
  documents: string[];
  found: string[];
  multi: boolean;
  rows: DocumentRow[];
  contradictions: number;
  cross_document_links: number;
}

export interface IntegrityIssue {
  id: string;
  code: string;
  severity: string;
  bib_key: string | null;
  file: string | null;
  line: number | null;
  detail: string;
  suppressed: boolean;
  /** bibliography (default) or document: the deterministic document checks */
  group?: "bibliography" | "document";
}

export interface Report {
  schema_version: number;
  profile?: DocProfile;
  run: {
    run_id: string;
    status: string;
    models: string[];
    llm_cost_usd: number;
    llm_calls: number;
    started_at: string;
    finished_at: string;
    counts: { claims: number; units: number; verified_this_run: number; reused: number };
    source_coverage: { full_text: number; abstract_only: number; none: number };
    notes: string[];
    report_language?: string;
  };
  findings: Finding[];
  units: Unit[];
  integrity: IntegrityIssue[];
  bib_corrections?: BibCorrection[];
  sources: { bib_key: string; status: string; provider: string | null; link: string | null }[];
  changes?: Changes | null;
  compiled_pdf?: string | null;
  reference_document?: { name: string; file: string | null; pages: number } | null;
  claims?: ClaimRow[];
  reanchor?: Placement[];
  links?: ClaimLink[];
  link_orphans?: { target: string; dependent: string; premise: string; status: string }[];
  figures?: FigureInfo[];
  documents?: { documents: DocumentRow[]; contradictions: number; cross_document_links: number } | null;
  corpus?: (Omit<CorpusInfo, "allowed_providers" | "tool_cli_consent" | "stores_text"> & {
    unreadable: { path: string; ref: string; status: string; reason: string }[];
  }) | null;
}

export interface Outline {
  kind: "latex" | "markdown" | "docx" | "multi";
  main: string | null;
  /** multi-document projects: the documents checked as manuscripts */
  documents?: { document: string; kind: string; unit_label: string }[];
  unit_label: "line" | "paragraph";
  sections: { title: string; cited: number; internal: number; role: string }[];
  roles: Record<string, number>;
  cited_claims: number;
  internal_candidates: number;
  keys: string[];
  diagnostics: { code: string; detail: string; file: string | null; line: number | null }[];
}

export interface SourceRow {
  bib_key: string;
  status: string;
  provider: string | null;
  version: string | null;
  link: string | null;
  openalex_id: string | null;
  file_kind: "pdf" | "text" | "abstract" | "none";
  landing_page: string | null;
  doi_url: string | null;
  title: string | null;
  year: string | null;
  authors: string[];
  verdicts: Partial<Record<Verdict, number>>;
}

export interface DocFile {
  path: string;
  unit: "line" | "paragraph" | "page";
  lines: string[];
  meta?: { title?: string; byline?: string; date?: string; url?: string; fetched_at?: string; two_column?: number[] };
}

export interface GraphNode {
  id: string;
  kind: "document" | "section" | "claim" | "work" | "entity" | "figure";
  label: string;
  text?: string;
  verdict?: Verdict | null;
  role?: string;
  origin?: string;
  etype?: string;
  file?: string;
  line?: number;
  section?: string;
  status?: string;
  bib_key?: string;
  year?: string | null;
  /** figure nodes */
  number?: string;
  caption?: string;
  png_sha?: string | null;
  key?: string;
  degree: number;
  pagerank: number;
  community: number;
}

export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  kind: string;
  verdict?: string;
  quote?: string;
}

export interface GraphData {
  nodes: GraphNode[];
  edges: GraphEdge[];
  stats: {
    counts: Record<string, number>;
    edges: number;
    extraction_cost: number;
    top_entities: { id: string; label: string; etype: string }[];
    sections: string[];
  };
}

export interface RunEvent {
  seq: number;
  type: "start" | "stage" | "plan" | "unit" | "batch" | "sources" | "notice" | "index" | "done" | "error";
  t: number;
  [k: string]: unknown;
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export interface FixProblem {
  id: string;
  kind: "statement" | "contradiction" | "bibliography" | "document_check";
  severity: "high" | "medium" | "low";
  file?: string | null;
  line?: number | null;
  label?: string | null;
  bib_key?: string | null;
  text?: string | null;
  needs_decision: boolean;
  issues: { finding?: string; type?: string; verdict?: string; against?: string; against_name?: string; code?: string; what_is_wrong?: string | null }[];
  question: { type: "decision" | "confirm"; ask: string; options: { id: string; label: string; text?: string }[]; recommended: string | null };
}
export interface FixProblems { folder: string; problems: FixProblem[]; counts: NonNullable<FixPlan["counts"]> }

export interface FixPlan {
  exists: boolean;
  default_model: string;
  default_effort?: string;
  plan?: string;
  counts?: { problems: number; decisions: number; confirmations: number; high: number; medium: number; low: number };
  generated_at?: string;
  drafted_by?: string | null;
  draft?: { model: string; effort?: string | null; cost_usd: number; error: string | null; missing: string[]; covered: number } | null;
  folder?: string;
  files?: { plan: string; problems: string };
  outdated?: boolean;
  id?: string | null;
}

export interface FixPlanProgress { total: number; open: number; resolved: number; open_ids: string[] }
export interface FixPlanPast {
  id: string;
  generated_at: string | null;
  counts: NonNullable<FixPlan["counts"]> | null;
  drafted_by: string | null;
  effort?: string | null;
  draft_error?: string | null;
  current: boolean;
  progress: FixPlanProgress | null;
}
export interface FixPlanPastDetail extends Omit<FixPlanPast, "effort" | "draft_error"> {
  plan: string;
  draft?: FixPlan["draft"];
  folder?: string;
  problems: (FixProblem & { open: boolean | null })[];
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, init);
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const j = await res.json();
      msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, msg);
  }
  return res.json() as Promise<T>;
}

const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export const api = {
  health: () => req<Health>("/api/health"),
  config: () => req<GlobalConfig>("/api/config"),
  saveConfig: (values: Record<string, string | null>) =>
    req<GlobalConfig>("/api/config", json("PUT", { values })),
  testConfig: (body: { target: "model" | "openalex" | "asta" | "vision"; model?: string }) =>
    req<TestResult>("/api/config/test", json("POST", body)),
  probeLocal: (target: "llamacpp" | "ollama") =>
    req<LocalProbe>("/api/config/test", json("POST", { target })),
  agentModels: (agent: string, refresh = false) =>
    req<AgentModels>(`/api/config/agents/${agent}/models${refresh ? "?refresh=true" : ""}`),
  projects: () => req<Project[]>("/api/projects"),
  project: (id: string) => req<Project>(`/api/projects/${id}`),
  createProject: (files: File[], name: string) => {
    const fd = new FormData();
    if (name) fd.append("name", name);
    for (const f of files) fd.append("files", f, (f as File & { relPath?: string }).relPath || f.name);
    return req<Project & { files: string[] }>("/api/projects", { method: "POST", body: fd });
  },
  openLocal: (path: string, name: string) =>
    req<Project>("/api/projects/local", json("POST", { path, name })),
  openUrl: (url: string, name: string) =>
    req<Project & { files: string[] }>("/api/projects/url", json("POST", { url, name })),
  profile: (id: string) => req<ProfileInfo>(`/api/projects/${id}/profile`),
  rename: (id: string, name: string) => req<Project>(`/api/projects/${id}`, json("PATCH", { name })),
  deleteProject: (id: string) => req<{ ok: boolean }>(`/api/projects/${id}`, { method: "DELETE" }),
  files: (id: string) => req<{ path: string; size: number; kind: string }[]>(`/api/projects/${id}/files`),
  uploadFiles: (id: string, files: File[]) => {
    const fd = new FormData();
    for (const f of files) fd.append("files", f, (f as File & { relPath?: string }).relPath || f.name);
    return req<{ files: string[] }>(`/api/projects/${id}/files`, { method: "POST", body: fd });
  },
  settings: (id: string) => req<WebSettings>(`/api/projects/${id}/settings`),
  review: (id: string, findingId: string, status: ReviewStatus, note = "") =>
    req<{ id: string; review: Review | null }>(`/api/projects/${id}/review/${findingId}`, json("PUT", { status, note })),
  saveSettings: (id: string, s: Partial<WebSettings>) =>
    req<WebSettings>(`/api/projects/${id}/settings`, json("PUT", s)),
  outline: (id: string) => req<Outline>(`/api/projects/${id}/outline`),
  documents: (id: string) => req<DocumentsInfo>(`/api/projects/${id}/documents`),
  startRun: (id: string, opts: { force?: boolean; dry_run?: boolean; recheck?: "cascaded" } = {}) =>
    req<JobSnapshot>(`/api/projects/${id}/runs`, json("POST", opts)),
  currentRun: (id: string) =>
    req<JobSnapshot & { log?: RunEvent[] }>(`/api/projects/${id}/runs/current`),
  cancelRun: (id: string) => req<{ cancelled: boolean }>(`/api/projects/${id}/runs/cancel`, { method: "POST" }),
  report: (id: string) => req<Report>(`/api/projects/${id}/report`),
  fixPlan: (id: string) => req<FixPlan>(`/api/projects/${id}/fixplan`),
  fixPlanProblems: (id: string) => req<FixProblems>(`/api/projects/${id}/fixplan.json`),
  fixPlanHistory: (id: string) => req<{ plans: FixPlanPast[] }>(`/api/projects/${id}/fixplan/history`),
  fixPlanPast: (id: string, hid: string) => req<FixPlanPastDetail>(`/api/projects/${id}/fixplan/history/${encodeURIComponent(hid)}`),
  deleteFixPlanPast: (id: string, hid: string) =>
    req<{ deleted: string }>(`/api/projects/${id}/fixplan/history/${encodeURIComponent(hid)}`, { method: "DELETE" }),
  makeFixPlan: (id: string, opts: { model?: string | null; effort?: string | null; no_model?: boolean } = {}) =>
    req<FixPlan>(`/api/projects/${id}/fixplan`, json("POST", opts)),
  document: (id: string) => req<{ kind: string; files: DocFile[] }>(`/api/projects/${id}/document`),
  sources: (id: string) => req<SourceRow[]>(`/api/projects/${id}/sources`),
  uploadSourcePdf: (id: string, key: string, file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return req<{ saved: string }>(`/api/projects/${id}/sources/${encodeURIComponent(key)}/pdf`, {
      method: "POST",
      body: fd,
    });
  },
  setVerdict: (id: string, body: { claim: string; label: VerdictLabel | "clear"; source?: string | null; note?: string; evidence?: unknown }) =>
    req<VerdictChange>(`/api/projects/${id}/verdicts`, json("PUT", body)),
  placeVerdict: (id: string, body: { target: string; action: "confirm" | "attach" | "delete"; claim?: string }) =>
    req<{ target: string; action: string; new_target: string | null }>(`/api/projects/${id}/verdicts/confirm`, json("POST", body)),
  editLink: (id: string, body: { action: LinkAction; dependent: string; premise: string; kind?: LinkKind | null; group?: string | null; note?: string }) =>
    req<LinkChange>(`/api/projects/${id}/links`, json("PUT", body)),
  detectLinks: (id: string) =>
    req<{ links: number; active: number; suggested: number }>(`/api/projects/${id}/links/detect`, json("POST", {})),
  verifyLinks: (id: string, body: { model?: string; checks?: number } = {}) =>
    req<{ links: number; active: number; suggested: number; rejected: number; model_calls: number }>(`/api/projects/${id}/links/verify`, json("POST", body)),
  linksEstimate: (id: string) => req<LinksEstimate>(`/api/projects/${id}/links/estimate`),
  checkLinks: (id: string) => req<JobSnapshot>(`/api/projects/${id}/links/check`, json("POST", {})),
  previewVerdict: (id: string, body: { claim: string; label: VerdictLabel | "clear"; source?: string | null }) =>
    req<CascadePreview>(`/api/projects/${id}/cascade/preview`, json("POST", body)),
  recheckEstimate: (id: string) => req<RecheckEstimate>(`/api/projects/${id}/cascade/recheck`),
  setKind: (id: string, claim: string, kind: ClaimKind | "clear") =>
    req<{ claim: string; previous: { kind: ClaimKind } | null; cascade?: RecheckEstimate | null }>(`/api/projects/${id}/kinds`, json("PUT", { claim, kind })),
  stale: (id: string) => req<StaleInfo>(`/api/projects/${id}/stale`),
  watch: (id: string) => req<WatchStatus>(`/api/projects/${id}/watch`),
  corpus: (id: string) => req<CorpusInfo>(`/api/projects/${id}/corpus`),
  indexCorpus: (id: string) => req<JobSnapshot>(`/api/projects/${id}/corpus/index`, json("POST", {})),
  setDocument: (id: string, document: string, changes: Record<string, unknown>) =>
    req<{ document: string; record: Record<string, unknown> | null }>(`/api/projects/${id}/corpus/documents`, json("PUT", { document, changes })),
  setMatch: (id: string, key: string, document: string | null) =>
    req<{ key: string; document: string | null }>(`/api/projects/${id}/corpus/matches`, json("PUT", { key, document })),
  attributions: (id: string) => req<AttributionsInfo>(`/api/projects/${id}/attributions`),
  setAttribution: (id: string, phrase: string, target: string | null) =>
    req<{ phrase: string; record: { target: string } | null }>(`/api/projects/${id}/attributions/map`, json("PUT", { phrase, target })),
  setSpeaker: (id: string, transcript: string, label: string, name: string | null) =>
    req<{ transcript: string; label: string; name: string | null }>(`/api/projects/${id}/attributions/speakers`, json("PUT", { transcript, label, name })),
  documentView: (id: string, document: string) =>
    req<DocView>(`/api/projects/${id}/corpus/view?document=${encodeURIComponent(document)}`),
  graph: (id: string, rebuild = false) =>
    req<GraphData>(`/api/projects/${id}/graph${rebuild ? "?rebuild=true" : ""}`),
};

export const urls = {
  report: (id: string, fmt: string) => `/api/projects/${id}/report.${fmt}`,
  sourceFile: (id: string, key: string, download = false) =>
    `/api/projects/${id}/sources/${encodeURIComponent(key)}/file${download ? "?download=true" : ""}`,
  sourcesZip: (id: string) => `/api/projects/${id}/sources.zip`,
  corrections: (id: string) => `/api/projects/${id}/corrections.bib`,
  annotated: (id: string) => `/api/projects/${id}/annotated.pdf`,
  commentsDocx: (id: string) => `/api/projects/${id}/comments.docx`,
  fixPlan: (id: string, fmt: "md" | "json") => `/api/projects/${id}/fixplan.${fmt}`,
  fixPlanPast: (id: string, hid: string, fmt: "md" | "json") => `/api/projects/${id}/fixplan/history/${encodeURIComponent(hid)}/download.${fmt}`,
  matrix: (id: string, fmt: "xlsx" | "csv") => `/api/projects/${id}/matrix.${fmt}`,
  /** a rendered figure from the image path in the report (.texclaim/figures/<sha>.png) */
  figure: (id: string, image: string) =>
    `/api/projects/${id}/figures/${image.split("/").pop()?.replace(/\.png$/, "")}.png`,
  rawFile: (id: string, path: string) => `/api/projects/${id}/files/raw?path=${encodeURIComponent(path)}`,
  events: (id: string, after = -1) => `/api/projects/${id}/events?after=${after}`,
};
