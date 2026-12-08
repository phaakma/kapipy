# export.py
"""
Functions for validating and requesting exports from the Koordinates API.

Includes parameter validation and export job submission with error handling.
"""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any
import logging
from .custom_errors import ExportError, HTTPError, RateLimited

if TYPE_CHECKING:
    from .session_manager import SessionManager

logger = logging.getLogger(__name__)


def validate_export_params(
    session: "SessionManager",
    id: str,
    data_type: str,
    kind: str,
    export_format: str,
    crs: str = None,
    filter_geometry: dict = None,
    **kwargs: Any,
) -> bool:
    """
    Validates export parameters for a given item.

    Parameters:
        session (SessionManager): The GISK session, which sends the request.
        id (str): The ID of the item to export.
        data_type (str): The type of data ('layer' or 'table').
        kind (str): The kind of export (e.g., 'shp', 'geojson').
        export_format (str): The format for the export.
        crs (str, optional): Coordinate Reference System, if applicable.
        filter_geometry (dict, optional): Spatial filter_geometry for the export.
        **kwargs: Additional parameters for the export.

    Returns:
        bool: True if the export parameters are valid, False otherwise.

    Raises:
        ValueError: If the data type is unsupported or not implemented, or if validation fails.
    """

    logger.debug("Validating export parameters")

    api_url = session.api_url
    api_url = api_url if api_url.endswith("/") else f"{api_url}/"
    if data_type == "layer":
        download_url = f"{api_url}layers/"
    elif data_type == "table":
        download_url = f"{api_url}tables/"
    else:
        raise ValueError(f"Unsupported or not implemented data type: {data_type}")
    validation_url = f"{api_url}exports/validate/"

    logger.debug(f"{download_url=}")

    data = {
        "items": [{"item": f"{download_url}{id}/"}],
        "formats": {f"{kind}": export_format},
        **kwargs,
    }

    if data_type == "layer" and crs:
        data["crs"] = crs
    if data_type == "layer" and filter_geometry:
        data["extent"] = filter_geometry
        logger.debug(f'Validating data extent: {data["extent"]}')

    is_valid = False

    try:
        response = session.request("POST", validation_url, json=data)

        # if response has any 200 status code, check for validation errors
        if response.status_code in (200, 201):
            try:
                json_response = response.json()
                if any(
                    not item.get("is_valid", "true") for item in json_response["items"]
                ):
                    err = "An error occurred when attempting to validate an export with this configuration. Check for 'invalid_reasons' in the logs."
                    logger.error(err)
                    logger.error(json_response["items"])
                    raise ValueError(err)
                is_valid = True
            except ValueError as e:
                err = f"Error parsing JSON from export validation: {e}"
                logger.debug(err)
                raise ValueError(err)

    except HTTPError as e:
        logger.error(f"HTTP error during validation: {e.status} - {e.body}")
        if (
            e.status is not None
            and 400 <= e.status < 500
            and not isinstance(e, RateLimited)
        ):
            raise ValueError(
                f"Bad request ({e.status}) for URL {validation_url}: {e.body}"
            ) from e
        raise

    logger.debug(f"Export parameters passed validation check. {is_valid=}")
    return is_valid


def request_export(
    session: "SessionManager",
    id: str,
    data_type: str,
    kind: str,
    export_format: str,
    crs: str = None,
    filter_geometry: dict = None,
    **kwargs: Any,
) -> dict:
    """
    Requests an export of a given item from the Koordinates API.

    Parameters:
        session (SessionManager): The GISK session, which sends the request.
        id (str): The ID of the item to export.
        data_type (str): The type of data ('layer' or 'table').
        kind (str): The kind of export (e.g., 'shp', 'geojson').
        export_format (str): The format for the export.
        crs (str, optional): Coordinate Reference System, if applicable.
        filter_geometry (dict, optional): Spatial filter_geometry for the export.
        **kwargs: Additional parameters for the export.

    Returns:
        dict: The response from the export request, typically containing job details.

    Raises:
        ExportError: If the export request fails or if the response cannot be parsed.
        ValueError: If the data type is unsupported or not implemented.
    """

    api_url = session.api_url
    api_url = api_url if api_url.endswith("/") else f"{api_url}/"
    export_url = f"{api_url}exports/"
    if data_type == "layer":
        download_url = f"{api_url}layers/"
    elif data_type == "table":
        download_url = f"{api_url}tables/"
    else:
        raise ValueError(f"Unsupported or not implemented data type: {data_type}")
    logger.debug(f"{download_url=}")

    data = {
        "items": [{"item": f"{download_url}{id}/"}],
        "formats": {f"{kind}": export_format},
        **kwargs,
    }

    if data_type == "layer" and crs:
        data["crs"] = crs
    if data_type == "layer" and filter_geometry:
        data["extent"] = filter_geometry

    logger.debug(f"Export request: {data=}")

    request_datetime = datetime.now(timezone.utc).replace(tzinfo=None)
    try:
        # Never retried: a retry could create a duplicate export job.
        response = session.request("POST", export_url, json=data, retry=False)
    except HTTPError as e:
        err = f"Failed export request with status code: {e.status if e.status is not None else 'unknown'}"
        logger.debug(err)
        logger.debug(e)
        raise ExportError(err) from e
    try:
        json_response = response.json()
    except ValueError as e:
        err = f"Error parsing JSON from export request: {e}"
        logger.debug(err)
        raise ExportError(err) from e

    # The session adds the Authorization header, so no header is recorded.
    headers = {}
    return {
        "request_url": export_url,
        "request_method": "POST",
        "request_time": request_datetime,
        "request_headers": headers,
        "request_params": data,
        "response": json_response
    }