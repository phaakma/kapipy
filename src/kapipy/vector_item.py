from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Union
import logging

from .data_classes import BaseItem, VectorItemData
from .conversion import (
    bbox_sdf_into_cql_filter,
    geom_sdf_into_cql_filter,
    bbox_gdf_into_cql_filter,
    geom_gdf_into_cql_filter,
    get_data_type,
    unsupported_geometry_error,
)

if TYPE_CHECKING:
    from .wfs_response import WFSResponse

logger = logging.getLogger(__name__)

QUERY_GEOMETRY_TYPES = "a GeoDataFrame or a spatially enabled DataFrame"


@dataclass
class VectorItem(BaseItem):
    """
    Represents a vector item in the GISK content system.

    Inherits from BaseItem and provides methods for querying and retrieving changesets via WFS.
    """
    data: VectorItemData

    def query(
        self,
        *,
        from_time: str = None,
        to_time: str = None,
        cql_filter: str = None,
        out_sr: int = None,
        out_fields: str | list[str] = None,
        result_record_count: int = None,
        overlap: timedelta = None,
        bbox: str = None,
        bbox_geometry: Union["gpd.GeoDataFrame", "pd.DataFrame"] = None,
        filter_geometry: Union["gpd.GeoDataFrame", "pd.DataFrame"] = None,
        spatial_rel: str = None,
        **kwargs: Any,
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
            out_sr (int, optional): The spatial reference system code to use for the query.
            out_fields (str, list of strings, optional): Attribute fields to include in the response.
            result_record_count (int, optional): Restricts the maximum number of results to return.
            bbox (str, optional): A WFS bbox string, passed to the service unchanged.
            bbox_geometry (gdf or sdf): A dataframe that is converted to a bounding box and used to spatially filter the response.
                It is projected to the layer's native CRS, and the bounding box is written in that CRS's EPSG axis order.
                A GeoDataFrame with no CRS is assumed to be in the layer's native CRS.
            filter_geometry (gdf or sdf): A dataframe that is used to spatially filter the response.
                It is projected to the layer's native CRS, and its WKT is written in that CRS's EPSG axis order.
                A GeoDataFrame with no CRS is assumed to be in the layer's native CRS.
            **kwargs: Additional parameters for the WFS query.

        Returns:
            WFSResponse: The features, with a flag saying whether they are a changeset.

        Raises:
            ValueError: If the arguments conflict, or a changeset cannot be requested.
            TypeError: If bbox_geometry or filter_geometry is not a GeoDataFrame or spatially enabled DataFrame.
        """

        logger.info(f"Executing WFS query for item with id: {self.id}")

        # Handle bbox

        if bbox is not None and cql_filter is not None:
            raise ValueError(
                "Cannot process both bbox string and cql_filter together."
            )

        if bbox is not None and (
            bbox_geometry is not None or filter_geometry is not None
        ):
            raise ValueError(
                "Cannot process both a bbox string and a geometry together."
            )

        if bbox_geometry is not None and filter_geometry is not None:
            raise ValueError(
                "Cannot process both a bbox_geometry and filter_geometry together."
            )

        if bbox_geometry is not None:
            data_type = get_data_type(bbox_geometry)
            if data_type == "sdf":
                cql_filter = bbox_sdf_into_cql_filter(
                    sdf=bbox_geometry,
                    geometry_field=self.data.geometry_field,
                    srid=self.data.crs.srid,
                    cql_filter=cql_filter,
                )
            elif data_type == "gdf":
                cql_filter = bbox_gdf_into_cql_filter(
                    gdf=bbox_geometry,
                    geometry_field=self.data.geometry_field,
                    srid=self.data.crs.srid,
                    cql_filter=cql_filter,
                )
            else:
                raise unsupported_geometry_error(
                    "bbox_geometry", bbox_geometry, QUERY_GEOMETRY_TYPES
                )

        if filter_geometry is not None:
            data_type = get_data_type(filter_geometry)
            if data_type == "sdf":
                cql_filter = geom_sdf_into_cql_filter(
                    sdf=filter_geometry,
                    geometry_field=self.data.geometry_field,
                    srid=self.data.crs.srid,
                    cql_filter=cql_filter,
                    spatial_rel=spatial_rel,
                )
            elif data_type == "gdf":
                cql_filter = geom_gdf_into_cql_filter(
                    gdf=filter_geometry,
                    geometry_field=self.data.geometry_field,
                    srid=self.data.crs.srid,
                    cql_filter=cql_filter,
                    spatial_rel=spatial_rel,
                )
            else:
                raise unsupported_geometry_error(
                    "filter_geometry", filter_geometry, QUERY_GEOMETRY_TYPES
                )

        if out_sr is None:
            out_sr = self.data.crs.srid

        return self._run_wfs_query(
            from_time=from_time,
            to_time=to_time,
            cql_filter=cql_filter,
            out_fields=out_fields,
            result_record_count=result_record_count,
            wfs_kwargs=kwargs,
            srs_name=f"EPSG:{out_sr}",
            bbox=bbox,
            out_sr=out_sr,
            overlap=overlap,
        )

    def __str__(self) -> str:
        """
        Returns a user-friendly string representation of the vector item.

        Returns:
            str: A string describing the vector item.
        """

        return f"Item id: {self.id}, type: {self.type}, title: {self.title}"

    def __repr__(self) -> str:
        """
        Returns an unambiguous string representation of the VectorItem.

        Returns:
            str: Detailed string representation of the VectorItem.
        """
        return (
            f"VectorItem(id={self.id!r}, type={self.type!r}, title={self.title!r}, "
            f"kind={self.kind!r}, data={self.data!r})"
        )