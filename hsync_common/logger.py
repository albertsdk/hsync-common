# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2025 Alberto Basso

"""
Shared logging primitives used by HSYNC projects.

Provides the constants, rotation defaults, the canonical log-line grammar
(:data:`LOG_LINE_RE`, :func:`format_log_line`) and a configurable
:class:`BaseInterceptHandler` that bridges stdlib ``logging`` to
loguru. Project-specific format functions and ``setup_logging``
wrappers live in the consumer projects.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from types import FrameType
from typing import Any, Final

from loguru import logger

from hsync_common.labels import colorize_labels
from hsync_common.text import escape_loguru_markup

# =============================================================================
# Color tags shared across projects
# =============================================================================

# Following industry-standard log coloring conventions:
# - Timestamps: dim/muted to reduce visual noise
# - DEBUG: gray/dim - low priority, verbose information
# - INFO: default/white - normal operational messages
# - SUCCESS: green - positive outcomes
# - WARNING: yellow - attention needed but not critical
# - ERROR: red - failures that need investigation
# - CRITICAL: bold red - severe issues requiring immediate action
LEVEL_STYLES: dict[str, tuple[str, str]] = {
    "DEBUG": ("<dim>", "</dim>"),
    "INFO": ("", ""),
    "SUCCESS": ("<green>", "</green>"),
    "WARNING": ("<yellow>", "</yellow>"),
    "ERROR": ("<red>", "</red>"),
    "CRITICAL": ("<bold><red>", "</red></bold>"),
}

#: Every severity a HSYNC component may emit, in increasing order of urgency.
#: The single vocabulary of the log-line grammar: a line whose level is not in
#: this tuple is not a HSYNC log line. Derived from :data:`LEVEL_STYLES` so a
#: level can never be colorized without being readable (or vice versa).
LOG_LEVELS: Final[tuple[str, ...]] = tuple(LEVEL_STYLES)

# =============================================================================
# Log Rotation Defaults
# =============================================================================

# Default rotation: rotate when file reaches 10 MB
DEFAULT_LOG_ROTATION: Final[str] = "10 MB"

# Default retention: keep logs for 7 days
DEFAULT_LOG_RETENTION: Final[str] = "7 days"

# Default compression: xz (LZMA2) for better space efficiency than gz.
# xz achieves ~30-40 % better compression ratio at the cost of slightly more
# CPU during rotation — acceptable since rotation is infrequent.
# Both "xz" and "gz" are natively supported by loguru and Python's stdlib.
DEFAULT_LOG_COMPRESSION: Final[str] = "xz"


def get_rotation_config() -> dict[str, str | None]:
    """
    Read log rotation configuration from environment variables.

    Returns a dict suitable for passing to ``logger.add(...)``::

        rotation, retention, compression
    """
    return {
        "rotation": os.environ.get("HSYNC_LOG_ROTATION", DEFAULT_LOG_ROTATION),
        "retention": os.environ.get("HSYNC_LOG_RETENTION", DEFAULT_LOG_RETENTION),
        "compression": os.environ.get("HSYNC_LOG_COMPRESSION", DEFAULT_LOG_COMPRESSION),
    }


# =============================================================================
# Stdlib logging -> loguru bridge
# =============================================================================


class BaseInterceptHandler(logging.Handler):
    """
    Bridge stdlib :mod:`logging` records to loguru.

    Subclasses (or callers) can customize behavior via constructor flags:

    - ``escape_markup``: when ``True``, neutralize loguru markup (``{`` / ``}``
      format placeholders and the ``<`` that opens a color tag) in the log
      message via :func:`escape_loguru_markup`. Useful when third-party
      libraries log JSON payloads, templated strings, or qualified names
      containing ``<locals>`` (e.g. tenacity retry messages).
    - ``bind_extra``: optional zero-argument callable returning a mapping of
      extra fields to bind to the loguru logger before emitting (e.g. a
      per-request correlation id).
    """

    def __init__(
        self,
        *,
        escape_markup: bool = False,
        bind_extra: Callable[[], dict] | None = None,
    ) -> None:
        super().__init__()
        self._escape_markup = escape_markup
        self._bind_extra = bind_extra

    def emit(self, record: logging.LogRecord) -> None:
        """Redirect a stdlib log record to loguru."""
        try:
            level: str | int = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno

        # Find caller from where the logged message originated
        frame: FrameType | None = logging.currentframe()
        depth = 2
        while frame and frame.f_code.co_filename == logging.__file__:
            frame = frame.f_back
            depth += 1

        message = record.getMessage()
        if self._escape_markup:
            message = escape_loguru_markup(message)

        target = logger
        if self._bind_extra is not None:
            target = logger.bind(**self._bind_extra())

        target.opt(depth=depth, exception=record.exc_info).log(level, message)


# =============================================================================
# Record formatting
# =============================================================================


# =============================================================================
# The canonical log-line grammar
# =============================================================================

# Every component writes the same record shape, whatever its sink:
#
#     <timestamp> - [<pid>] [<correlation field> ...] LEVEL: <message>
#
# ``build_record_formatter`` renders it for the loguru sinks (CLI, server);
# ``format_log_line`` renders it for producers without a loguru stack (the
# Desktop, which prints the engine's output in a Qt widget). Consumers parse it
# with ``LOG_LINE_RE`` instead of re-encoding the shape: the Desktop colors the
# level from it (``hsync_desktop/log_style.py``) and harvests the client's last
# errors from it (``hsync_desktop/engine/process.py``).
#
# The ``Z`` suffix is only truthful when the rendered instant is UTC, so the
# timestamp is normalized (see ``_render_timestamp``).
LOG_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?P<timestamp>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z)"
    r" - (?P<fields>(?:\[[^\]\n]*\] ?)+)"
    r"(?P<level>" + "|".join(LOG_LEVELS) + r"): (?P<message>[^\n]*)"
)


def _render_timestamp(moment: datetime) -> str:
    """Render *moment* as ISO-8601 with milliseconds and a trailing ``Z``.

    An aware datetime is converted to UTC first, because the ``Z`` suffix must
    never label a local wall clock (that reads as a lie to whoever compares two
    lines of the same panel). A naive datetime is taken as UTC: callers holding
    a local clock must attach its zone instead of relying on the reader.
    """
    if moment.tzinfo is not None:
        moment = moment.astimezone(UTC)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def format_log_line(
    level: str,
    message: str,
    *,
    fields: Iterable[str] = (),
    pid: int | None = None,
    timestamp: datetime | None = None,
) -> str:
    """Render one log line in the canonical HSYNC grammar.

    Produces ``<timestamp> - [<pid>] [<field> ...] LEVEL: <message>``: the exact
    shape :func:`build_record_formatter` renders for the loguru sinks, so a
    producer that does not log through loguru still emits lines a single reader
    understands. The correlation *fields* are what distinguishes the producers,
    not the layout: ``[<client_id>]`` for the client, ``[desktop]`` for the GUI
    (which has no client session and therefore no CID).

    Args:
        level: One of :data:`LOG_LEVELS` (upper case). An unknown level is
            rejected instead of being written as an unparseable line.
        message: Free-form message; newlines are kept verbatim (they are the
            continuation of the same record, e.g. a pretty-printed payload).
        fields: Correlation fields rendered after the pid, each in brackets.
        pid: Process id to render; defaults to the current process.
        timestamp: Instant to render, rendered in UTC. Defaults to now.

    Raises:
        ValueError: If *level* is not in :data:`LOG_LEVELS`.

    Consumers: ``hsync-desktop`` (``main_window/ui.py::UiBuildMixin._append_desktop_log``);
    the produced grammar is parsed by ``hsync-desktop/log_style.py::_fallback_runs``
    and ``hsync-desktop/engine/process.py::HsyncEngine._on_stdout`` through
    :data:`LOG_LINE_RE`.
    """
    if level not in LOG_LEVELS:
        raise ValueError(f"unknown log level {level!r}; expected one of {LOG_LEVELS}")

    moment = timestamp if timestamp is not None else datetime.now(UTC)
    prefix = f"[{os.getpid() if pid is None else pid}]"
    for field in fields:
        prefix += f" [{field}]"
    return f"{_render_timestamp(moment)} - {prefix} {level}: {message}"


def format_timestamp(record: Mapping[str, Any]) -> str:
    """Return an ISO-8601 millisecond timestamp with a trailing ``Z``."""
    return _render_timestamp(record["time"])


def build_record_formatter(
    *,
    colored: bool,
    extra_fields: Iterable[str] = (),
    message_transform: Callable[[Mapping[str, Any], str], str] | None = None,
    timestamp_formatter: Callable[[Mapping[str, Any]], str] | None = None,
) -> Callable[[Mapping[str, Any]], str]:
    """Build a loguru format function shared across projects.

    The produced function renders records as::

        <timestamp> - [<pid>] [<field> ...] <LEVEL>: <message>

    Args:
        colored: When True, wrap the timestamp in ``<dim>`` tags and the level
            name in the per-level color tags from :data:`LEVEL_STYLES` so
            loguru colorizes the output. When False, emit plain text.
        extra_fields: Names of ``record["extra"]`` keys to render, in order,
            each inside square brackets after the pid (e.g. ``"request_id"``).
            Missing values render as ``"N/A"``.
        message_transform: Optional callback ``(record, message) -> message``
            applied to the message before rendering (e.g. to colorize action
            labels or append a JSON payload).
        timestamp_formatter: Optional callback ``record -> timestamp`` used
            instead of :func:`format_timestamp` (e.g. to render the timestamp
            in a configured local timezone). Defaults to UTC.

    Returns:
        A callable suitable for the ``format`` argument of ``logger.add``.
    """
    fields = tuple(extra_fields)
    render_timestamp = timestamp_formatter or format_timestamp

    def _formatter(record: Mapping[str, Any]) -> str:
        timestamp = render_timestamp(record)
        level = record["level"].name
        message = record["message"]
        if message_transform is not None:
            message = message_transform(record, message)

        extra = record.get("extra", {})
        prefix = f"[{record['process'].id}]"
        for field in fields:
            prefix += f" [{extra.get(field, 'N/A')}]"

        if colored:
            level_start, level_end = LEVEL_STYLES.get(level, ("", ""))
            return f"<dim>{timestamp}</dim> - {prefix} {level_start}{level}{level_end}: {message}\n"
        return f"{timestamp} - {prefix} {level}: {message}\n"

    return _formatter


# =============================================================================
# Message transforms (label colorizing + JSON payload append)
# =============================================================================

# A '<' that is not already backslash-escaped. ``BaseInterceptHandler`` escapes
# stdlib records before loguru sees them, so escaping an already-escaped '<'
# again would turn ``\<locals>`` into ``\\<locals>`` (a literal backslash then
# the invalid ``<locals>`` tag).
_UNESCAPED_OPEN_ANGLE: Final[re.Pattern[str]] = re.compile(r"(?<!\\)<")


def escape_unparsed_angle_brackets(message: str) -> str:
    """Backslash-escape ``<`` in *message*, leaving an already-escaped one alone.

    Needed because a colorized sink parses the formatted line for color tags: a
    ``<fp>``-style placeholder in a path or a recovery hint would make loguru
    raise and drop the record. A stdlib record already lost its markup in
    :class:`BaseInterceptHandler`, so re-escaping it would corrupt the output
    (see :data:`_UNESCAPED_OPEN_ANGLE`).

    Consumers: :func:`build_message_transform` (``hsync-client``/``hsync-server``
    sinks).
    """
    return _UNESCAPED_OPEN_ANGLE.sub(r"\\<", message)


def json_payload(record: Mapping[str, Any]) -> dict | None:
    """Return the ``json_data`` payload carried by *record*, if any.

    Loguru exposes ``extra`` differently depending on how it was supplied, so
    both shapes are accepted: ``log.bind(json_data=…)/opt(...)`` lands in
    ``record["extra"]["json_data"]``, while ``extra={...}`` nests it one level
    deeper (``record["extra"]["extra"]["json_data"]``).

    Consumers: :func:`build_message_transform`; ``hsync-client`` tests.
    """
    extra = record.get("extra", {})
    if "json_data" in extra:
        return extra["json_data"]
    nested = extra.get("extra")
    if isinstance(nested, dict):
        return nested.get("json_data")
    return None


def _append_json_payload(record: Mapping[str, Any], message: str) -> str:
    """Append a pretty-printed, markup-escaped ``json_data`` payload, if any."""
    payload = json_payload(record)
    if not payload:
        return message
    return f"{message}\n{escape_loguru_markup(json.dumps(payload, indent=2, default=str))}"


def build_message_transform(
    *,
    colors: bool,
) -> Callable[[Mapping[str, Any], str], str]:
    """Build the standard ``message_transform`` for :func:`build_record_formatter`.

    The single definition both projects install, so the client and the server
    cannot drift:

    - ``colors=True`` for a colorized sink: escape the unparsed ``<``, colorize
      the action labels (:func:`hsync_common.labels::colorize_labels`).
    - ``colors=False`` for a plain/file sink, which loguru does not parse for
      markup: the message is left verbatim.

    Both variants then append any ``json_data`` payload the record carries.

    Consumers: ``hsync-client/logger.py`` and ``hsync-server/logger.py``.
    """
    if colors:

        def _colored(record: Mapping[str, Any], message: str) -> str:
            return _append_json_payload(
                record,
                colorize_labels(escape_unparsed_angle_brackets(message), use_colors=True),
            )

        return _colored

    def _plain(record: Mapping[str, Any], message: str) -> str:
        return _append_json_payload(record, message)

    return _plain


# =============================================================================
# Handler configuration
# =============================================================================


class _BestEffortStream:
    """A console-stream proxy that drops writes to a stream that went away.

    A console sink is best-effort by nature: a CLI whose parent closed the pipe,
    or a test harness that tore its captured stream down, has nobody left to read
    the line. Without this proxy loguru's writer thread raises
    ``ValueError: I/O operation on closed file`` for every record it can no longer
    deliver and prints a "Logging error in Loguru Handler" block — noise that
    hides real failures. The rotating **file** sink deliberately keeps its errors:
    those are the ones a reader needs.

    Every other attribute is delegated, so loguru sees a normal text stream.
    """

    __slots__ = ("_stream",)

    def __init__(self, stream: Any) -> None:
        self._stream = stream

    def write(self, message: str) -> int:
        """Write *message*, reporting 0 when the destination is already closed."""
        try:
            written = self._stream.write(message)
        except (ValueError, OSError):
            return 0
        return written if isinstance(written, int) else len(message)

    def flush(self) -> None:
        """Flush the destination, ignoring a stream that went away."""
        try:
            self._stream.flush()
        except (ValueError, OSError):
            pass

    def isatty(self) -> bool:
        """Whether the destination is a terminal (never when it is closed)."""
        try:
            return bool(self._stream.isatty())
        except (AttributeError, ValueError, OSError):
            return False

    @property
    def encoding(self) -> str:
        """The destination's encoding (``utf-8`` when it cannot report one)."""
        value = getattr(self._stream, "encoding", None)
        return value if isinstance(value, str) and value else "utf-8"

    def __getattr__(self, name: str) -> Any:
        """Delegate anything else loguru asks for (``fileno``, ``stop``) as-is."""
        return getattr(self._stream, name)


def configure_handlers(
    *,
    level: str,
    console_format: Callable[[Mapping[str, Any]], str] | str,
    colorize: bool,
    intercept_factory: Callable[[], logging.Handler],
    intercept_logger_names: Iterable[str],
    logfile: str | None = None,
    file_format: Callable[[Mapping[str, Any]], str] | str | None = None,
    serialize_console: bool = False,
    enqueue: bool = False,
    patcher: Callable[[Any], None] | None = None,
    stdlib_level: int | str = 0,
) -> None:
    """Apply the common loguru handler setup shared by the projects.

    Removes existing handlers, adds a stdout handler (optionally a JSON
    serialized one), optionally a rotating file handler, and routes stdlib
    logging through ``intercept_factory`` for the given logger names. This is the
    one sink recipe: a project supplies its formats and its correlation fields,
    never its own handler wiring.

    Args:
        level: Upper-case loguru level name (e.g. ``"INFO"``).
        console_format: Format function or string for the stdout handler.
        colorize: Whether to enable loguru color-tag processing on stdout.
        intercept_factory: Zero-argument callable returning a fresh intercept
            handler instance for stdlib logging.
        intercept_logger_names: Stdlib logger names to route through loguru.
        logfile: Optional path enabling a rotating file handler.
        file_format: Format for the file handler (defaults to ``console_format``).
        serialize_console: When True, emit JSON on stdout instead of using
            ``console_format`` (used by the server's JSON mode).
        enqueue: Move formatting and the write syscall to loguru's dedicated
            thread. The client's sinks need it (a per-file log line during a burst
            otherwise throttles the watcher thread); callers that must read the
            output right after a log call wait with ``logger.complete()``.
        patcher: Optional ``logger.configure(patcher=…)`` callback, e.g. the
            client's per-session CID injection.
        stdlib_level: Level for ``logging.basicConfig``. ``0`` (NOTSET) is the
            usual loguru recipe; a project whose library records would otherwise
            pay the ``findCaller`` walk for records the sinks then drop passes its
            resolved level instead.
    """
    logger.remove()

    if patcher is not None:
        logger.configure(patcher=patcher)

    if serialize_console:
        logger.add(
            _BestEffortStream(sys.stdout),
            level=level,
            format="{message}",
            serialize=True,
            enqueue=enqueue,
        )
    else:
        logger.add(
            _BestEffortStream(sys.stdout),
            level=level,
            format=console_format,  # type: ignore[arg-type]
            colorize=colorize,
            enqueue=enqueue,
        )

    if logfile:
        rotation_config = get_rotation_config()
        logger.add(
            logfile,
            level=level,
            format=file_format if file_format is not None else console_format,  # type: ignore[arg-type]
            colorize=False,
            encoding="utf-8",
            rotation=rotation_config["rotation"],
            retention=rotation_config["retention"],
            compression=rotation_config["compression"],
            enqueue=enqueue,
        )

    logging.basicConfig(handlers=[intercept_factory()], level=stdlib_level, force=True)
    for logger_name in intercept_logger_names:
        logging.getLogger(logger_name).handlers = [intercept_factory()]
        logging.getLogger(logger_name).propagate = False
