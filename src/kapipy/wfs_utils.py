import os
import tempfile
import json
import logging
from typing import TYPE_CHECKING, Any, Literal
from .custom_errors import HTTPError

if TYPE_CHECKING:
    from .session_manager import SessionManager

logger = logging.getLogger(__name__)

# --- Configuration ---
DEFAULT_WFS_SERVICE = "WFS"
DEFAULT_WFS_VERSION = "2.0.0"
DEFAULT_WFS_REQUEST = "GetFeature"
DEFAULT_WFS_OUTPUT_FORMAT = "json"
DEFAULT_SRSNAME = "EPSG:2193"
MAX_PAGE_FETCHES = 1000
DEFAULT_FEATURES_PER_PAGE = 10000

# The request headers recorded in the audit log. The session adds the
# Authorization header itself, so it never appears here.
WFS_REQUEST_HEADERS = {"Content-Type": "application/x-www-form-urlencoded"}


def _get_kapipy_temp_file(suffix=".geojson", prefix="wfs_") -> str:
    """
    Returns a path to a unique temp file inside a 'kapipy' subdirectory
    of the system temp directory. The file is not opened, only created securely.
    """
    temp_root = tempfile.gettempdir()
    kapipy_dir = os.path.join(temp_root, "kapipy")

    # Ensure directory exists (safe to call even if it already exists)
    os.makedirs(kapipy_dir, exist_ok=True)

    # Create a unique temporary file path
    fd, temp_file_path = tempfile.mkstemp(
        dir=kapipy_dir, prefix=prefix, suffix=suffix, text=True
    )
    os.close(fd)  # We only need the path; we'll reopen later

    return temp_file_path


# --- Internal helper to fetch a single page ---
def _fetch_single_page_data(session: "SessionManager", url: str, params: dict) -> dict:
    # A GetFeature POST is an idempotent read, so the session may retry it.
    return session.post(url, data=params, headers=WFS_REQUEST_HEADERS, retry=True)


# --- Helper for building WFS params ---
def _build_wfs_params(
    typeNames: str,
    srsName: str,
    cql_filter: str | None,
    bbox: str | None,
    out_fields: str | list[str] | None,
    **other_wfs_params,
):
    params = {
        "service": DEFAULT_WFS_SERVICE,
        "version": DEFAULT_WFS_VERSION,
        "request": DEFAULT_WFS_REQUEST,
        "outputFormat": DEFAULT_WFS_OUTPUT_FORMAT,
        "typeNames": typeNames,
        "srsName": srsName,
        **{k: v for k, v in other_wfs_params.items()},
    }

    if cql_filter is not None:
        params["cql_filter"] = cql_filter
    if bbox is not None:
        params["bbox"] = bbox
    if out_fields is not None:
        if isinstance(out_fields, list):
            out_fields = ",".join(out_fields)
        params["PropertyName"] = f"({out_fields})"

    return params


# --- DISK mode implementation ---
def _download_to_disk(
    session: "SessionManager",
    url: str,
    wfs_params: dict,
    temp_file_path: str,
    page_count: int,
    result_record_count: int | None,
) -> int:
    """Stream features to disk as a valid GeoJSON FeatureCollection."""
    os.makedirs(os.path.dirname(temp_file_path), exist_ok=True)

    total_features = 0
    pages_fetched = 0
    start_index = 0
    first_feature_written = False

    with open(temp_file_path, "w", encoding="utf-8") as f:
        f.write('{"type": "FeatureCollection", "features": [\n')
        f.flush()

        while pages_fetched < MAX_PAGE_FETCHES:
            wfs_params["startIndex"] = start_index
            wfs_params["count"] = page_count

            try:
                page_data = _fetch_single_page_data(session, url, wfs_params)
            except HTTPError as e:
                logger.error(f"Error fetching page {pages_fetched}: {e}")
                raise
            if not page_data or not isinstance(page_data, dict):
                break

            features = page_data.get("features", [])
            if not features:
                break
            if result_record_count is not None:
                features = features[: result_record_count - total_features]

            for feature in features:
                if first_feature_written:
                    f.write(",\n")
                else:
                    first_feature_written = True
                json.dump(feature, f)
                total_features += 1

            f.flush()
            logger.debug(f"Written {total_features} features so far...")

            if len(features) < page_count:
                break
            if (
                result_record_count is not None
                and total_features >= result_record_count
            ):
                break

            start_index += page_count
            pages_fetched += 1

        f.write(f'\n], "totalFeatures": {total_features}}}')
        f.flush()

    return total_features


# --- MEMORY mode implementation ---
def _download_to_memory(
    session: "SessionManager",
    url: str,
    wfs_params: dict,
    page_count: int,
    result_record_count: int | None,
) -> dict:
    """Load all features into memory (original behaviour)."""
    all_features = []
    start_index = 0
    pages_fetched = 0
    result = None

    while pages_fetched < MAX_PAGE_FETCHES:
        wfs_params["startIndex"] = start_index
        wfs_params["count"] = page_count

        try:
            page_data = _fetch_single_page_data(session, url, wfs_params)
        except HTTPError as e:
            logger.error(f"Error fetching page {pages_fetched}: {e}")
            raise

        if not page_data or not isinstance(page_data, dict):
            break

        if result is None:
            result = page_data

        features = page_data.get("features", [])
        if not features:
            break

        if result_record_count is not None:
            features = features[: result_record_count - len(all_features)]
        all_features.extend(features)
        if len(features) < page_count:
            break
        if result_record_count is not None and len(all_features) >= result_record_count:
            break

        start_index += page_count
        pages_fetched += 1

    result["features"] = all_features
    result["totalFeatures"] = len(all_features)
    result.pop("numberReturned", None)
    return result


# --- Public main methods ---
def wfs_request_params(
    typeNames: str,
    srsName: str = DEFAULT_SRSNAME,
    cql_filter: str = None,
    bbox: str = None,
    out_fields: str | list[str] = None,
    result_record_count: int = None,
    page_count: int = DEFAULT_FEATURES_PER_PAGE,
    cache_mode: Literal["DISK", "MEMORY"] = "MEMORY",
    temp_file_path: str | None = None,
    **other_wfs_params: Any,
) -> dict:
    """
    Returns the WFS parameters that ``download_wfs_data`` sends for the same
    arguments, without the paging keys. It takes the same arguments, so the
    download-only ones (``result_record_count``, ``page_count``, ``cache_mode``
    and ``temp_file_path``) are left out the same way.
    """
    return _build_wfs_params(
        typeNames, srsName, cql_filter, bbox, out_fields, **other_wfs_params
    )


def download_wfs_data(
    url: str,
    typeNames: str,
    session: "SessionManager",
    srsName: str = DEFAULT_SRSNAME,
    cql_filter: str = None,
    bbox: str = None,
    out_fields: str | list[str] = None,
    result_record_count: int = None,
    page_count: int = DEFAULT_FEATURES_PER_PAGE,
    cache_mode: Literal["DISK", "MEMORY"] = "MEMORY",
    temp_file_path: str | None = None,
    **other_wfs_params: Any,
) -> dict:
    """
    Downloads features from a WFS service.
    - In DISK mode: streams to a GeoJSON file (safe, low memory).
    - In MEMORY mode: stores all features in memory (fast but risky for large data).

    Returns:
        dict: ``{"geojson": ..., "totalFeatures": n}`` in MEMORY mode, or
        ``{"file_path": ..., "totalFeatures": n}`` in DISK mode. Request
        metadata for the audit log is built by the query layer, not here.
    """
    if session is None:
        raise HTTPError("A session must be provided.")
    if not typeNames:
        raise HTTPError("Typenames must be provided.")

    if result_record_count is not None and result_record_count < page_count:
        page_count = result_record_count

    wfs_params = _build_wfs_params(
        typeNames, srsName, cql_filter, bbox, out_fields, **other_wfs_params
    )

    if cache_mode == "DISK":
        if not temp_file_path:
            # Create a unique, writable temp file automatically
            temp_file_path = _get_kapipy_temp_file(suffix=".geojson")
            logger.info(
                f"No temp_file_path specified; using system temp file: '{temp_file_path}'"
            )
        total_features = _download_to_disk(
            session, url, wfs_params, temp_file_path, page_count, result_record_count
        )
        return {
            "file_path": os.path.abspath(temp_file_path),
            "totalFeatures": total_features,
        }
    if cache_mode == "MEMORY":
        geojson = _download_to_memory(
            session, url, wfs_params, page_count, result_record_count
        )
        return {
            "geojson": geojson,
            "totalFeatures": geojson.get("totalFeatures", None),
        }
    raise ValueError("Invalid cache_mode. Use 'DISK' or 'MEMORY'.")
