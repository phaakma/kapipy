# Errors & logging

## Exceptions

Every exception kapipy raises on purpose derives from `kapipy.custom_errors.KapipyError`. Catch it to handle any kapipy failure in one place:

```python
from kapipy.gis import GISK
from kapipy.custom_errors import KapipyError

gis = GISK(name="linz", api_key="your-api-key")
try:
    item = gis.content.get("50772")
    data = item.query()
except KapipyError as e:
    print(f"kapipy failed: {e}")
```

The same classes can be imported from `kapipy` itself, for example `from kapipy import KapipyError`.

### The hierarchy

```text
KapipyError
├── HTTPError
│   ├── BadRequest          400
│   ├── Unauthorized        401, 403
│   ├── NotFound            404
│   ├── RateLimited         429
│   └── ServerError         5xx and other error statuses
│       └── TransportError  no response: a network error or timeout
├── ExportError             an export request or download failed
├── UnknownItemTypeError    an item kind kapipy does not support
└── BackendUnavailable      geopandas or arcgis is missing or fails to import
```

### HTTP errors

A failed request raises the `HTTPError` subclass that matches the response status. Each carries:

- `status`: the HTTP status code, or `None` when no response was received.
- `url`: the request URL. It never contains the API key.
- `body`: the first 500 characters of the response body.

`RateLimited` also has `retry_after`, the seconds the server asked the client to wait, if it said.

```python
from kapipy.custom_errors import NotFound, Unauthorized

try:
    item = gis.content.get("999999999")
except NotFound:
    print("No such item.")
except Unauthorized:
    print("Check the API key and its permissions.")
```

!!! note "Upgrading from 0.4"
    A raw `httpx.HTTPStatusError` or `httpx.RequestError` no longer reaches your code. Replace `except httpx.HTTPStatusError` with `except kapipy.custom_errors.HTTPError` (or a subclass), and `except httpx.RequestError` with `except TransportError`.

### Retries

Idempotent reads (GETs and WFS GetFeature requests) are retried on a network error, a timeout and a 429, 502, 503 or 504 response, with exponential backoff and jitter. `GISK(max_retries=3)` sets the number of retries; `0` turns them off. A `Retry-After` header is honoured up to 60 s; a longer one raises `RateLimited` (or `ServerError` for a 502–504) at once, with `retry_after` set. Export requests are never retried, so a retry cannot create a duplicate job. The exception you catch is the one from the last attempt.

### Other exceptions

- `ExportError`: an export request failed, chained to the underlying `HTTPError`. `ContentManager.download` carries on past a failed job, stores the exception on the job's `download_error` attribute, and raises one `ExportError` listing the failed jobs after the last one.
- `BackendUnavailable`: `.gdf` or `.sdf` was asked for and geopandas or arcgis is not installed or fails to import. The message names the backend and the fix, and the import error is chained. It is also an `ImportError` and a `ValueError`, so older `except ValueError` handlers still catch it.
- `UnknownItemTypeError`: the item's kind is not one kapipy supports.

Invalid arguments, such as an unknown portal name or a bad `filter_crs`, raise the built-in `ValueError`, not a `KapipyError`.

## Logging

kapipy logs through Python's standard `logging` module, on loggers named after its modules (`kapipy.session_manager`, `kapipy._geometry` and so on). It adds no handlers, so nothing is shown until your script configures logging:

```python
import logging

logging.basicConfig(level=logging.INFO)
```

What kapipy logs, by level:

- `DEBUG`: every request kapipy sends (on `kapipy.session_manager`, without the API key) and the CRS transformation chosen for a filter geometry (on `kapipy._geometry`).
- `INFO`: progress, for example a full query run because the audit database had no baseline.
- `WARNING`: retries, and data kapipy had to coerce, such as a field read as a string because its values did not match its type.

To see kapipy's debug output without everyone else's:

```python
logging.getLogger("kapipy").setLevel(logging.DEBUG)
```

### Quietening httpx

kapipy sends its requests with [httpx](https://www.python-httpx.org/), which logs a line for every request at INFO. Before 0.5, importing kapipy set the `httpx` logger to WARNING; it no longer changes loggers it does not own. To hide those lines, add this one line to your script:

```python
logging.getLogger("httpx").setLevel(logging.WARNING)
```
