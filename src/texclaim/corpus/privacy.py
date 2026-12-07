"""Who may read a folder's passages (PLAN_V4 §6.8).

- A `confidential` folder's passages go only to models on the allowed-providers list
  (`privacy.allowed_providers`, `TEXCLAIM_ALLOWED_PROVIDERS`; default: llama.cpp, Ollama and the
  offline demo). The list covers every model a check may call: verification (which also screens
  statements and translates search terms), the vision model and the blind link checks. Agent CLIs
  (`cli:*`) count as hosted, so they need an explicit entry such as `cli:claude*`. With a
  confidential folder attached, linked web pages are not fetched.
- Agent CLIs that cannot turn their tools off (`cli:codex`, `cli:agy`) are refused for folder
  checks unless the user consents (`--allow-tool-cli`, `privacy.tool_cli_consent`): the passages
  are third-party text that could carry instructions.
- Before folder passages go to a hosted model, the check says so.
"""

from __future__ import annotations

from fnmatch import fnmatchcase

from texclaim.config import ConfigError, Settings

TOOL_CLIS = ("cli:codex", "cli:agy")


def is_local(model: str | None) -> bool:
    from texclaim.verifier.local_server import is_local as local

    return bool(model) and (model == "demo" or local(model))


def is_hosted(model: str | None) -> bool:
    return bool(model) and model != "none" and not is_local(model)


def is_tool_cli(model: str | None) -> bool:
    return bool(model) and any(model == t or model.startswith(t + "/") for t in TOOL_CLIS)


def allowed(model: str, patterns: list[str]) -> bool:
    return any(fnmatchcase(model, p.strip()) for p in patterns if p.strip())


def models_used(settings: Settings) -> list[tuple[str, str]]:
    """(role, model) of every model a check with these settings may call."""
    out = []
    if settings.model:
        out.append(("verification, screening and translation", settings.model))
    v = settings.vision_model
    if v and v != "none" and v != settings.model:
        out.append(("figures", v))
    d = settings.dependencies
    if d.verify == "model":
        for m in [d.verify_model, *d.verify_models]:
            if m and m != settings.model:
                out.append(("link checks", m))
    return out


def confidential(settings: Settings) -> list[str]:
    return [f.path for f in settings.corpus.folders if f.privacy == "confidential"]


def check(settings: Settings) -> list[str]:
    """Raise ConfigError when a model may not read an attached folder; else the notices to show
    before the check (hosted models that will read folder passages)."""
    folders = settings.corpus.folders
    if not folders:
        return []
    notices = []
    conf = confidential(settings)
    used = models_used(settings)
    if conf:
        bad = [(role, m) for role, m in used if not allowed(m, settings.privacy.allowed_providers)]
        if bad:
            role, m = bad[0]
            raise ConfigError(
                f"the folder {conf[0]} is confidential and {m} ({role}) is not an allowed "
                "provider; use a local model or add it to the allowed providers "
                "(TEXCLAIM_ALLOWED_PROVIDERS or privacy.allowed_providers)"
            )
    tools = [m for _r, m in used if is_tool_cli(m)]
    if tools and not settings.privacy.tool_cli_consent:
        raise ConfigError(
            f"{tools[0]} cannot turn its tools off, and folder passages are third-party text "
            "that could carry instructions; choose cli:claude, cli:pi or an API model, or allow it "
            "with --allow-tool-cli (privacy.tool_cli_consent = true)"
        )
    hosted = sorted({m for _r, m in used if is_hosted(m)})
    if hosted:
        names = ", ".join(f.path for f in folders)
        notices.append(
            f"passages from {names} will be sent to {', '.join(hosted)} (a hosted model); mark a "
            "folder confidential to allow only local or approved models"
        )
    return notices


def without_fetching(settings: Settings) -> Settings:
    """Linked pages are not fetched while a confidential folder is attached."""
    if confidential(settings) and settings.links.web_fetch != "off":
        return settings.model_copy(
            update={"links": settings.links.model_copy(update={"web_fetch": "off"})}
        )
    return settings
