"""Settings resolution (PLAN §5).

Non-secrets: CLI flag -> environment -> paper config -> global config -> default.
Secrets: CLI flag -> environment -> OS keyring -> global config. Never read from the paper config.
"""

from __future__ import annotations

import os
import re
import stat
import tomllib
import warnings
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from texclaim import paths

KEYRING_SERVICE = "texclaim"
_SECRET_FIELD = re.compile(r"(api[_-]?key|secret|token|passw(or)?d)", re.I)


class ConfigError(Exception):
    """Usage or configuration problem; the CLI maps it to exit code 2."""


class EvidenceSettings(BaseModel):
    strategy: Literal["auto", "full", "passages"] = "auto"
    full_text_max_tokens: int = 60000
    passage_budget_tokens: int = 8000


class SourceSettings(BaseModel):
    order: list[str] = Field(
        default_factory=lambda: [
            "local",
            "cache",
            "openalex_content",
            "oa_locations",
            "arxiv",
            "asta",
            "abstract",
        ]
    )
    openalex_max_usd_per_run: float = 0.50
    arxiv_max_downloads_per_run: int = 30
    # Crossref fallback and published-version lookup for the bibliography checks
    check_metadata: bool = True


class BudgetSettings(BaseModel):
    max_llm_usd_per_run: float = 5.00
    concurrency: int = 4


class InternalSettings(BaseModel):
    """Checks of uncited claims against the manuscript itself (abstract, body, conclusions)."""

    enabled: bool = True
    # Empty = whole document. Otherwise section titles (case-insensitive substring of the
    # section path) or the roles "abstract" / "conclusion".
    sections: list[str] = Field(default_factory=list)
    # auto: the model screens candidate sentences when it can, else heuristics
    screening: Literal["auto", "llm", "heuristic", "none"] = "auto"
    max_claims: int = 150


class DependencySettings(BaseModel):
    """Links between claims of the document (PLAN_V4 §4)."""

    # auto (default): the free detectors, plus model links when the blind link checks are on
    # and the main model is a measured remote or subscription model (PLAN_LINKS L3); free:
    # duplicates, evidence and cue links (no model calls); llm: always ask the model for links
    # too (batched, cached per statement); off: no automatic links (yours still apply)
    detect: Literal["auto", "free", "llm", "off"] = "auto"
    # evidence links from internal checks: auto = active for models whose measured accuracy is
    # at least 0.85 (texclaim.deps.detect.MEASURED_ACCURACY), suggested for the others
    evidence_links: Literal["auto", "active", "suggested"] = "auto"
    # more models to treat as measured (their evidence links are active under auto)
    trusted_models: list[str] = Field(default_factory=list)
    # blind link checks (texclaim.deps.verify): model = every automatic link is checked by
    # independent model calls and cascades only when they agree; with no usable model (none,
    # demo) automatic links stay suggested. off = the detectors' own statuses (phase 24 rule).
    verify: Literal["model", "off"] = "model"
    # Which automatic links pass verdicts on. confirmed (default since the held-out scoring of
    # 2026-12-08, PLAN_LINKS L4/L5): none; an automatic link that would cascade stays suggested
    # ("the checks agree; confirm to apply") until a person confirms it. checked: the links the
    # blind checks verify (and, with verify = off, the detectors' active links) cascade.
    auto_cascade: Literal["confirmed", "checked"] = "confirmed"
    verify_model: str | None = None  # default: the main model
    # one model per check, by position: check 1, check 2, and the tie-break or third check
    # ("" = verify_model); a stronger model can be chosen for any of them
    verify_models: list[str] = Field(default_factory=list)
    verify_checks: int = Field(default=2, ge=1, le=3)  # independent checks per link
    # two checks that disagree (one says the link holds, the other no link) are decided by a
    # third check (framing `reviewer`, model verify_models[2]): verified when 2 of 3 say it holds
    # and none says the reverse (PLAN_LINKS L3)
    verify_tiebreak: bool = True
    verify_batch: int = Field(default=8, ge=1, le=20)  # links per request (8: evals/deps)


class CascadeSettings(BaseModel):
    """What happens when a verdict passes on to the statements that rest on it (PLAN_V4 §5)."""

    # re-checks after your verdicts and link edits: auto (the default: run them at once in the web
    # app, with the next check in the CLI), ask (offer them with an estimate), never (do not offer
    # them). Sets caused by a model's verdict are
    # only offered. `check --recheck cascaded` runs every offered re-check.
    recheck: Literal["ask", "auto", "never"] = "auto"


class FigureSettings(BaseModel):
    """Claims about figures, checked against the figure with a vision model (PLAN_V4 §15.2)."""

    enabled: bool = True


class TableSettings(BaseModel):
    """Figures looked up in tables and computed in code (PLAN_V4 §6.6, phase 27b)."""

    # look the figures of statements up in CSV/TSV/XLSX/ODS/PC-Axis sources and in the
    # manuscript's own tables (non-academic profiles); off = rows as text only
    enabled: bool = True


class LinkSettings(BaseModel):
    """Links and source footnotes as citations in non-academic documents (PLAN_V4 §6.4, §6.8)."""

    # fetch linked web pages: auto = on for the news profile, off otherwise (the check says how
    # many were not fetched); on; off
    web_fetch: Literal["auto", "on", "off"] = "auto"
    # intranet address prefix -> local folder, e.g. {"https://intranet.example.com/docs/" =
    # "/mnt/share/docs"}: links under the prefix are read from the folder, never fetched
    folders: dict[str, str] = Field(default_factory=dict)
    fetch_ttl_days: float = Field(default=7.0, ge=0)  # fetched pages are reused this long


class CorpusFolder(BaseModel):
    """One attached folder of documents and its privacy class (PLAN_V4 §6.8)."""

    path: str  # relative to the paper folder, or absolute
    # confidential: its passages go only to allowed providers and web fetching is off;
    # public: any model (a warning names the hosted ones)
    privacy: Literal["confidential", "public"] = "public"


class CorpusSettings(BaseModel):
    """Checks against folders of documents (PLAN_V4 §6.5, phase 27)."""

    folders: list[CorpusFolder] = Field(default_factory=list)
    # uncited statements get a `@corpus` unit (screening and internal.max_claims apply)
    uncited: bool = True
    documents: int = Field(default=6, ge=1, le=20)  # documents per statement
    passages: int = Field(default=3, ge=1, le=10)  # passages per document
    passage_budget_tokens: int = Field(default=6000, ge=500, le=60000)
    workers: int | None = Field(default=None, ge=0, le=64)  # indexing processes (None = auto)

    @field_validator("folders", mode="before")
    @classmethod
    def _strings(cls, v):
        if isinstance(v, list):
            return [{"path": x} if isinstance(x, str) else x for x in v]
        return v


class PrivacySettings(BaseModel):
    """Which models may read a confidential folder (PLAN_V4 §6.8). Patterns use * and ?: e.g.
    "llamacpp/*", "ollama/*", "azure/my-tenant-*", "cli:claude*". Agent CLIs (`cli:*`) count as
    hosted. Covers verification, screening, translation, link checks and the vision model."""

    allowed_providers: list[str] = Field(
        default_factory=lambda: ["llamacpp/*", "ollama/*", "ollama_chat/*", "demo"]
    )
    # agent CLIs that cannot turn their tools off (cli:codex, cli:agy) read folder passages only
    # with this consent (`--allow-tool-cli`)
    tool_cli_consent: bool = False


class Settings(BaseModel):
    main: str | None = None
    # multi-document projects (phase 30): "all" (every manuscript document of the folder) or a
    # list of documents; each is checked as a manuscript and the others are its folder. None =
    # one manuscript (or the choice the last `check --all` stored in .texclaim/documents.json)
    documents: list[str] | None = None
    # the reference document (`check --against`): every statement gets one check against it
    against: str | None = None
    # what kind of document this is (texclaim.profiles): auto decides once per project and
    # stores the decision in .texclaim/profile.json
    profile: Literal["auto", "academic", "report", "compliance", "contract", "news",
                     "statistics"] = "auto"  # fmt: skip
    # claim types checked in non-academic profiles; None = the profile's defaults
    claim_types: list[
        Literal["fact", "number", "date", "quote", "entity", "definition", "obligation",
                "procedure", "opinion"]
    ] | None = None  # fmt: skip
    model: str | None = None
    # the model that reads figures; None = the main model when it can read images; "none" = off
    vision_model: str | None = None
    # the model that writes the fix plan's questions (texclaim fix-plan); None = a strong default
    fix_model: str | None = None
    # thinking effort of the fix model; None = high
    fix_effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None
    report_language: Literal["auto", "en", "es"] = "auto"
    # How much text one citation is checked against: auto lets the model decide from context
    claim_scope: Literal["auto", "sentence", "two", "paragraph"] = "auto"
    fail_on: list[str] = Field(default_factory=lambda: ["contradicted", "missing_bib_entry"])
    extra_cite_commands: list[str] = Field(default_factory=list)
    pdf_dirs: list[str] = Field(default_factory=lambda: ["papers"])
    contact_email: str | None = None
    offline: bool = False
    evidence: EvidenceSettings = Field(default_factory=EvidenceSettings)
    sources: SourceSettings = Field(default_factory=SourceSettings)
    budget: BudgetSettings = Field(default_factory=BudgetSettings)
    internal: InternalSettings = Field(default_factory=InternalSettings)
    dependencies: DependencySettings = Field(default_factory=DependencySettings)
    cascade: CascadeSettings = Field(default_factory=CascadeSettings)
    figures: FigureSettings = Field(default_factory=FigureSettings)
    tables: TableSettings = Field(default_factory=TableSettings)
    links: LinkSettings = Field(default_factory=LinkSettings)
    corpus: CorpusSettings = Field(default_factory=CorpusSettings)
    privacy: PrivacySettings = Field(default_factory=PrivacySettings)

    @field_validator("documents", mode="before")
    @classmethod
    def _documents(cls, v):
        if isinstance(v, str):
            return [v]
        return v

    def public_dict(self) -> dict[str, Any]:
        """Effective settings, safe to store (contains no secrets by construction)."""
        return self.model_dump(mode="json")


# environment variable -> dotted setting path
ENV_SETTINGS = {
    "TEXCLAIM_MODEL": "model",
    "TEXCLAIM_VISION_MODEL": "vision_model",
    "TEXCLAIM_FIX_MODEL": "fix_model",
    "TEXCLAIM_FIX_EFFORT": "fix_effort",
    "TEXCLAIM_CONTACT_EMAIL": "contact_email",
    "TEXCLAIM_REPORT_LANGUAGE": "report_language",
    "TEXCLAIM_CLAIM_SCOPE": "claim_scope",
    "TEXCLAIM_MAX_USD": "budget.max_llm_usd_per_run",
    "TEXCLAIM_ALLOWED_PROVIDERS": "privacy.allowed_providers",
}
_LIST_SETTINGS = {"privacy.allowed_providers"}  # comma-separated in the environment
ENV_SECRETS = {"openalex_api_key": "OPENALEX_API_KEY", "asta_api_key": "ASTA_API_KEY"}


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as f:
            return tomllib.load(f)
    except FileNotFoundError:
        return {}
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: invalid TOML: {e}") from e


def _find_secret_fields(data: Any, prefix: str = "") -> list[str]:
    found: list[str] = []
    if isinstance(data, dict):
        for k, v in data.items():
            name = f"{prefix}{k}"
            if _SECRET_FIELD.search(str(k)):
                found.append(name)
            found.extend(_find_secret_fields(v, f"{name}."))
    return found


def _deep_merge(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _set_path(data: dict[str, Any], dotted: str, value: Any) -> None:
    *parents, leaf = dotted.split(".")
    for p in parents:
        data = data.setdefault(p, {})
    data[leaf] = value


def read_paper_config(paper: Path) -> dict[str, Any]:
    path = paths.paper_config_path(paper)
    data = _read_toml(path)
    bad = _find_secret_fields(data)
    if bad:
        raise ConfigError(
            f"{path} contains secret-like field(s): {', '.join(bad)}. "
            "Paper configs are committed and shared; put keys in the environment, "
            "the OS keyring or the global config instead."
        )
    return data


def read_global_config() -> dict[str, Any]:
    path = paths.global_config_path()
    if path.exists():
        try:
            if stat.S_IMODE(path.stat().st_mode) & 0o077:
                warnings.warn(
                    f"{path} is readable by other users; run `chmod 600 {path}`.",
                    stacklevel=2,
                )
        except OSError:
            pass
    return _read_toml(path)


def load_settings(
    paper: Path | None = None,
    cli: dict[str, Any] | None = None,
    env: dict[str, str] | None = None,
) -> Settings:
    """Resolve non-secret settings. `cli` uses dotted keys and omits unset (None) values."""
    env = os.environ if env is None else env
    glob = read_global_config()
    merged: dict[str, Any] = {}
    merged = _deep_merge(merged, glob.get("defaults", {}))
    if paper is not None:
        merged = _deep_merge(merged, read_paper_config(paper))
    for var, dotted in ENV_SETTINGS.items():
        if env.get(var):
            value = env[var]
            if dotted in _LIST_SETTINGS:
                value = [x.strip() for x in value.split(",") if x.strip()]
            _set_path(merged, dotted, value)
    for dotted, value in (cli or {}).items():
        if value is not None:
            _set_path(merged, dotted, value)
    try:
        return Settings.model_validate(merged)
    except Exception as e:  # pydantic ValidationError
        raise ConfigError(f"invalid settings: {e}") from e


def resolve_secret(
    name: str,
    cli_value: str | None = None,
    env: dict[str, str] | None = None,
) -> str | None:
    """Look up a secret (e.g. 'openalex_api_key'): CLI -> env -> keyring -> global config."""
    env = os.environ if env is None else env
    if cli_value:
        return cli_value
    var = ENV_SECRETS.get(name)
    if var and env.get(var):
        return env[var]
    try:
        import keyring  # optional extra

        value = keyring.get_password(KEYRING_SERVICE, name)
        if value:
            return value
    except Exception:  # noqa: BLE001 - keyring missing or backend unavailable
        pass
    return read_global_config().get("secrets", {}).get(name)


def require_model(settings: Settings) -> str:
    if not settings.model:
        raise ConfigError(
            "No model configured. Set TEXCLAIM_MODEL, pass --model, or add "
            'model = "<provider>/<model>" to .texclaim/config.toml.'
        )
    return settings.model
