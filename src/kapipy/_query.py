"""
Pure helpers for the WFS query template method, ``BaseItem._run_wfs_query``.

Each helper is one step of the query and makes no HTTP request, so it can be
tested on its own. The template runs them in order: resolve the changeset
window, choose the type name, download, build the audit record, and return a
``WFSResponse``.
"""

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

logger = logging.getLogger(__name__)

AUDIT_MANAGER = "AUDIT_MANAGER"

# Paging keys are set per page by the download, so they are not part of the request.
PAGING_KEYS = ("startIndex", "count")


def utc_now() -> datetime:
    """Now, as a timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def parse_utc(text: Any) -> datetime | None:
    """
    Parses ISO text into a timezone-aware UTC datetime.

    A trailing ``Z`` means UTC, and naive text is read as UTC. Returns ``None``
    if the text is not ISO 8601.
    """
    if isinstance(text, datetime):
        value = text
    else:
        if not isinstance(text, str) or not text:
            return None
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            value = datetime.fromisoformat(text)
        except ValueError:
            return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def window_end_text(value: datetime) -> str:
    """The stored form of a window end: aware UTC ISO text, always with microseconds."""
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def wire_time(value: datetime) -> str:
    """The form sent in ``viewparams``: naive UTC ISO text with microseconds."""
    return value.astimezone(timezone.utc).replace(tzinfo=None).isoformat(timespec="microseconds")


@dataclass(frozen=True)
class ChangesetWindow:
    """
    The outcome of resolving ``from_time`` and ``to_time``.

    Attributes:
        viewparams (str | None): ``from:<from>;to:<to>``, or ``None`` for a plain query.
        is_changeset (bool): Whether the query asks for a changeset.
        window_end (datetime | None): For a changeset, the ``to`` that is sent,
            as aware UTC; ``None`` for a plain query, or if ``to`` is not ISO 8601.
    """

    viewparams: str | None
    is_changeset: bool
    window_end: datetime | None = None


def resolve_changeset_window(
    from_time: str | None,
    to_time: str | None,
    *,
    item_id: Any,
    supports_changesets: bool,
    audit_enabled: Callable[[], bool],
    baseline_window_end: Callable[[], str | None],
    overlap: timedelta | None = None,
    now: Callable[[], datetime] = utc_now,
) -> ChangesetWindow:
    """
    Resolves the changeset window of a query.

    With neither time given, the query is a plain query. ``from_time`` is
    required when ``to_time`` is given. ``from_time="AUDIT_MANAGER"`` starts at
    the window end of the latest baseline, less ``overlap``; with no baseline,
    the query is a plain query (logged at INFO). ``to_time`` defaults to
    ``now()``. Times the caller gives are sent unchanged.

    ``audit_enabled`` and ``baseline_window_end`` are called only for
    ``AUDIT_MANAGER``.

    Raises:
        ValueError: If the item does not support changesets, if ``from_time`` is
            missing, if ``AUDIT_MANAGER`` is used with auditing disabled, or if
            ``overlap`` is given without ``AUDIT_MANAGER`` or is not a
            non-negative ``timedelta``.
    """
    if overlap is not None:
        if from_time != AUDIT_MANAGER:
            raise ValueError('overlap can only be used with from_time="AUDIT_MANAGER".')
        if not isinstance(overlap, timedelta) or overlap < timedelta(0):
            raise ValueError("overlap must be a non-negative datetime.timedelta.")

    if from_time is None and to_time is None:
        return ChangesetWindow(viewparams=None, is_changeset=False)

    if not supports_changesets:
        logger.error(f"Item with id: {item_id} does not support changesets.")
        raise ValueError("This item does not support changesets.")
    if from_time is None:
        raise ValueError("from_time must be provided when querying with time filter.")

    if from_time == AUDIT_MANAGER:
        if audit_enabled() is not True:
            logger.error("Audit manager is not enabled for this session.")
            raise ValueError("Audit manager is not enabled for this session.")
        logger.debug(f"Looking up the changeset baseline for item with id: {item_id}")
        start = parse_utc(baseline_window_end())
        if start is None:
            logger.info(
                f"No changeset baseline found for item with id: {item_id} and this filter. "
                "Running a full query instead of a changeset."
            )
            return ChangesetWindow(viewparams=None, is_changeset=False)
        if overlap is not None:
            start -= overlap
        from_time = wire_time(start)

    if to_time is None:
        end = now()
        to_time = wire_time(end)
    else:
        end = parse_utc(to_time)
        if end is None:
            logger.warning(
                f"to_time {to_time!r} is not ISO 8601, so this changeset cannot be a baseline."
            )
    logger.debug(
        f"Fetching changeset time filter from {from_time} to {to_time} for item with id: {item_id}"
    )
    return ChangesetWindow(
        viewparams=f"from:{from_time};to:{to_time}", is_changeset=True, window_end=end
    )


def base_type_name(item_type: str, item_id: Any) -> str:
    """Returns the WFS type name without ``-changeset``: ``<type>-<id>``."""
    return f"{item_type}-{item_id}"


def filter_signature(type_name: str, cql_filter: str | None, bbox: str | None) -> str:
    """
    Returns the filter signature of a WFS fetch: the SHA-256 hex digest of
    canonical JSON built from the base type name, the final CQL filter and the
    bbox. Changing the keys would orphan every stored baseline.
    """
    if type_name.endswith("-changeset"):
        type_name = type_name[: -len("-changeset")]
    payload = json.dumps(
        {"bbox": bbox, "cql_filter": cql_filter, "type_name": type_name},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def type_name_for(item_type: str, item_id: Any, is_changeset: bool) -> str:
    """Returns the WFS type name, ``<type>-<id>``, with ``-changeset`` for a changeset."""
    type_name = base_type_name(item_type, item_id)
    return f"{type_name}-changeset" if is_changeset else type_name


@dataclass(frozen=True)
class AuditRecord:
    """
    One row of the audit database. Its fields are the keyword arguments of
    ``AuditManager.add_request_record``.
    """

    item_id: Any
    item_kind: str
    item_type: str
    request_type: str
    request_url: str
    request_method: str
    request_time: datetime
    request_headers: dict
    request_params: dict
    total_features: int | None
    window_end: datetime | None = None
    filter_signature: str | None = None


def build_audit_record(
    *,
    item_id: Any,
    item_kind: str,
    item_type: str,
    is_changeset: bool,
    url: str,
    headers: dict,
    wfs_params: dict,
    request_time: datetime,
    total_features: int | None,
    window_end: datetime | None = None,
    filter_signature: str | None = None,
) -> AuditRecord:
    """
    Builds the audit record of a WFS query from what the query layer knows.

    ``wfs_params`` are recorded without the paging keys. ``headers`` are the
    request's own headers; the session adds the Authorization header itself, so
    the key never reaches the audit database. ``filter_signature`` is ``None``
    for a fetch that can never be a baseline.
    """
    params = {k: v for k, v in wfs_params.items() if k not in PAGING_KEYS}
    return AuditRecord(
        item_id=item_id,
        item_kind=item_kind,
        item_type=item_type,
        request_type="wfs-changeset" if is_changeset else "wfs-query",
        request_url=url,
        request_method="POST",
        request_time=request_time,
        request_headers=dict(headers),
        request_params=params,
        total_features=total_features,
        window_end=window_end,
        filter_signature=filter_signature,
    )
