# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Environment settings utilities shared across HSYNC projects.

Provides a single implementation of ``.env`` file loading on top of
``python-dotenv``, with optional cache-invalidation callbacks so each
consumer can clear its own cached settings, and the operator-facing report of
invalid ``HSYNC_*`` variables.
"""

from collections.abc import Callable
from pathlib import Path

from dotenv import load_dotenv


def load_env_file(
    file_path: str | Path,
    on_loaded: Callable[[], None] | None = None,
) -> None:
    """
    Load environment variables from a file using python-dotenv.

    The file format supports:
    - KEY=value pairs (one per line)
    - Comments starting with #
    - Quoted values (single or double quotes)
    - export KEY=value syntax
    - Multiline values with quotes

    Environment variables already set (e.g., from CLI or shell) take
    precedence and are NOT overwritten by the file.

    Args:
        file_path: Path to the environment file.
        on_loaded: Optional callback invoked after a successful load,
            typically used to invalidate cached settings.

    Raises:
        FileNotFoundError: If the file does not exist.
    """
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"Environment file not found: {file_path}")

    # override=False ensures CLI/shell variables take precedence
    load_dotenv(dotenv_path=path, override=False)

    if on_loaded is not None:
        on_loaded()


def describe_settings_error(exc: BaseException, model_name: str) -> str | None:
    """Describe invalid ``HSYNC_*`` variables for the operator, without their values.

    Args:
        exc: The error that ended the command.
        model_name: Class name of the pydantic settings model of the caller.

    Returns:
        One ``;``-separated reason per invalid setting, or ``None`` when *exc* is
        not a validation error of that model.

    Consumers: ``hsync-client`` and ``hsync-server`` (their settings modules).
    """
    from pydantic import ValidationError

    if not isinstance(exc, ValidationError) or exc.title != model_name:
        return None
    reasons = []
    for error in exc.errors(include_url=False, include_context=False, include_input=False):
        reason = error["msg"].removeprefix("Value error, ")
        # A model-level validator has no location and names the variables itself.
        if error["loc"]:
            variable = f"HSYNC_{str(error['loc'][0]).upper()}"
            if variable not in reason:
                reason = f"{variable}: {reason}"
        reasons.append(reason)
    return "; ".join(reasons)
