"""
Pure helpers for the WFS query template method, ``BaseItem._run_wfs_query``.

Each helper is one step of the query and makes no HTTP request, so it can be
tested on its own. The template runs them in order: resolve the changeset
window, choose the type name, download, build the audit record, and return a
``WFSResponse``.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable

logger = logging.getLogger(__name__)

AUDIT_MANAGER = "AUDIT_MANAGER"

# Paging keys are set per page by the download, so they are not part of the request.
PAGING_KEYS = ("startIndex", "count")


def _utc_now_iso() -> str:
    """The default ``to_time``: now, in UTC, as naive ISO text with microseconds."""
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat()


@dataclass(frozen=True)
class ChangesetWindow:
    """
    The outcome of resolving ``from_time`` and ``to_time``.

    Attributes:
        viewparams (str | None): ``from:<from>;to:<to>``, or ``None`` for a plain query.
        is_changeset (bool): Whether the query asks for a changeset.
    """

    viewparams: str | None
    is_changeset: bool


def resolve_changeset_window(
    from_time: str | None,
    to_time: str | None,
    *,
    item_id: Any,
    supports_changesets: bool,
    audit_enabled: Callable[[], bool],
    latest_request_time: Callable[[], str | None],
    now: Callable[[], str] = _utc_now_iso,
) -> ChangesetWindow:
    """
    Resolves the changeset window of a query.

    With neither time given, the query is a plain query. ``from_time`` is
    required when ``to_time`` is given. ``from_time="AUDIT_MANAGER"`` takes the
    start from the ``request_time`` of the item's latest audit record; with no
    record, the query is a plain query. ``to_time`` defaults to ``now()``.

    ``audit_enabled`` and ``latest_request_time`` are called only for
    ``AUDIT_MANAGER``.

    Raises:
        ValueError: If the item does not support changesets, if ``from_time`` is
            missing, or if ``AUDIT_MANAGER`` is used with auditing disabled.
    """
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
        logger.debug(
            f"Fetching changeset time filter from audit manager for item with id: {item_id}"
        )
        from_time = latest_request_time()

    if from_time is None:
        # AUDIT_MANAGER found no record, so return all the data.
        logger.debug(
            f"No audit manager record found for item with id: {item_id}. Returning all data."
        )
        return ChangesetWindow(viewparams=None, is_changeset=False)

    if to_time is None:
        to_time = now()
    logger.debug(
        f"Fetching changeset time filter from {from_time} to {to_time} for item with id: {item_id}"
    )
    return ChangesetWindow(viewparams=f"from:{from_time};to:{to_time}", is_changeset=True)


def type_name_for(item_type: str, item_id: Any, is_changeset: bool) -> str:
    """Returns the WFS type name, ``<type>-<id>``, with ``-changeset`` for a changeset."""
    type_name = f"{item_type}-{item_id}"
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
) -> AuditRecord:
    """
    Builds the audit record of a WFS query from what the query layer knows.

    ``wfs_params`` are recorded without the paging keys. ``headers`` are the
    request's own headers; the session adds the Authorization header itself, so
    the key never reaches the audit database.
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
    )
