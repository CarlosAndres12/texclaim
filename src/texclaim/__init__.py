"""texclaim: incremental LaTeX claim and reference verification."""

import os as _os

# LiteLLM's default "DEV" mode loads any .env in the current folder on import, which would
# silently pull keys from the user's paper folder. texclaim loads its own .env (texclaim.dotenv).
_os.environ.setdefault("LITELLM_MODE", "PRODUCTION")

__version__ = "0.1.0"

import logging as _logging

# pypdf warns once per font it cannot fully decode ("fontTools is required ..."), hundreds of
# lines for one LaTeX PDF; the text is still read. Errors still show; --verbose logs the rest.
_logging.getLogger("pypdf").setLevel(_logging.ERROR)
