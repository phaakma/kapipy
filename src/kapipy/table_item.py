from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any
import logging

from .data_classes import BaseItem

if TYPE_CHECKING:
    from .wfs_response import WFSResponse

logger = logging.getLogger(__name__)


@dataclass
class TableItem(BaseItem):
    """
    Represents a table item in the GISK content system.

    Inherits from BaseItem and provides methods for querying and retrieving changesets via WFS.
    """

    def query(
        self,
        *,
        from_time: str = None,
        to_time: str = None,
        cql_filter: str = None,
        out_fields: str | list[str] = None,
        result_record_count: int = None,
        overlap: timedelta = None,
        **kwargs: Any
        ) -> "WFSResponse":
        """
        Executes a WFS query on the item.

        Parameters:
            from_time (str, optional): The start of a changeset window, ISO 8601 in UTC, or
                "AUDIT_MANAGER" to continue from the latest baseline: the last successful,
                uncapped query of this item with the same filter. With no baseline, a full
                query runs; check ``response.is_changeset``.
            to_time (str, optional): The end of a changeset window. Defaults to now, in UTC.
            overlap (datetime.timedelta, optional): Only with from_time="AUDIT_MANAGER":
                starts the window this much earlier, to allow for ingestion lag. Some
                changes are then returned twice.
            cql_filter (str, optional): The CQL filter to apply to the query.
            **kwargs: Additional parameters for the WFS query.

        Returns:
            WFSResponse: The rows, with a flag saying whether they are a changeset.

        Raises:
            ValueError: If a changeset cannot be requested.
        """
        logger.debug(f"Executing WFS query for item with id: {self.id}")

        return self._run_wfs_query(
            from_time=from_time,
            to_time=to_time,
            cql_filter=cql_filter,
            out_fields=out_fields,
            result_record_count=result_record_count,
            wfs_kwargs=kwargs,
            overlap=overlap,
        )

    def __repr__(self) -> str:
        return (
            f"TableItem(id={self.id!r}, type={self.type!r}, title={self.title!r}, kind={self.kind!r})"
        )

    def __str__(self) -> str:
        """
        Returns a user-friendly string representation of the table item.

        Returns:
            str: A string describing the table item.
        """
        return f"Item id: {self.id}, type: {self.type}, title: {self.title}"
