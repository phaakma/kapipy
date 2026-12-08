"""Tests for B21: the session retry loop, single and batch downloads."""

import hashlib
from datetime import datetime, timezone
from unittest.mock import MagicMock

import httpx
import pytest

from kapipy import custom_errors as ce
from kapipy.content_manager import ContentManager
from kapipy.export import request_export
from kapipy.gis import GISK
from kapipy.job_result import JobResult
from kapipy.session_manager import SessionManager
from kapipy.wfs_utils import download_wfs_data

PORTAL = "https://example.test/"
API_URL = f"{PORTAL}services/api/v1.x/"
URL = f"{API_URL}data/"
WFS_URL = f"{PORTAL}services/wfs/"


def make_session(handler, **kwargs):
    sleeps = []
    session = SessionManager(
        api_key="dummy-key",
        api_url=API_URL,
        service_url=f"{PORTAL}services/",
        wfs_url=WFS_URL,
        transport=httpx.MockTransport(handler),
        sleep=sleeps.append,
        **kwargs,
    )
    return session, sleeps


def sequence(*responses):
    """A handler that returns (or raises) each item in turn, recording requests."""
    items = list(responses)
    seen = []

    def handler(request):
        seen.append(request)
        item = items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    handler.seen = seen
    return handler


# --- retry counts ------------------------------------------------------------


@pytest.mark.parametrize("status", [429, 502, 503, 504])
def test_get_retried_on_retryable_status(status):
    handler = sequence(httpx.Response(status), httpx.Response(200, json={"ok": 1}))
    session, sleeps = make_session(handler)

    assert session.get(URL) == {"ok": 1}
    assert len(handler.seen) == 2
    assert len(sleeps) == 1


@pytest.mark.parametrize("exc", [httpx.ConnectError("x"), httpx.ReadTimeout("x")])
def test_get_retried_on_transport_error(exc):
    handler = sequence(exc, httpx.Response(200, json={"ok": 1}))
    session, _ = make_session(handler)

    assert session.get(URL) == {"ok": 1}
    assert len(handler.seen) == 2


def test_gives_up_after_max_retries():
    handler = sequence(*[httpx.Response(503)] * 4)
    session, sleeps = make_session(handler)

    with pytest.raises(ce.ServerError):
        session.get(URL)
    assert len(handler.seen) == 4  # one attempt plus 3 retries
    assert len(sleeps) == 3


def test_max_retries_zero_turns_retries_off():
    handler = sequence(httpx.Response(503))
    session, sleeps = make_session(handler, max_retries=0)

    with pytest.raises(ce.ServerError):
        session.get(URL)
    assert len(handler.seen) == 1
    assert sleeps == []


def test_gisk_passes_max_retries():
    gis = GISK(url=PORTAL, api_key="dummy-key", max_retries=1)
    assert gis.session.max_retries == 1
    assert GISK(url=PORTAL, api_key="dummy-key").session.max_retries == 3


@pytest.mark.parametrize("status", [400, 401, 404, 500])
def test_non_retryable_status_not_retried(status):
    handler = sequence(httpx.Response(status))
    session, _ = make_session(handler)

    with pytest.raises(ce.HTTPError):
        session.get(URL)
    assert len(handler.seen) == 1


def test_backoff_grows_and_is_capped():
    handler = sequence(*[httpx.Response(503)] * 8)
    session, sleeps = make_session(handler, max_retries=7)

    with pytest.raises(ce.ServerError):
        session.get(URL)
    for n, delay in enumerate(sleeps):
        base = min(30.0, 2**n)
        assert base <= delay <= base + 1.0


def test_post_not_retried_by_default():
    handler = sequence(httpx.Response(503))
    session, _ = make_session(handler)

    with pytest.raises(ce.ServerError):
        session.post(URL)
    assert len(handler.seen) == 1


# --- Retry-After ---------------------------------------------------------------


def test_retry_after_seconds_honoured():
    handler = sequence(
        httpx.Response(429, headers={"Retry-After": "7"}),
        httpx.Response(200, json={}),
    )
    session, sleeps = make_session(handler)

    session.get(URL)
    assert sleeps == [7.0]


def test_retry_after_on_503_honoured():
    handler = sequence(
        httpx.Response(503, headers={"Retry-After": "4"}),
        httpx.Response(200, json={}),
    )
    session, sleeps = make_session(handler)

    session.get(URL)
    assert sleeps == [4.0]


def test_retry_after_http_date_parsed():
    now = datetime(2026, 12, 8, 12, 0, 0, tzinfo=timezone.utc)
    assert ce._parse_retry_after("Tue, 08 Dec 2026 12:00:30 GMT", now=now) == 30.0
    assert ce._parse_retry_after("Tue, 08 Dec 2026 11:00:00 GMT", now=now) == 0.0
    assert ce._parse_retry_after("soon") is None


def test_retry_after_beyond_cap_raises_rate_limited_at_once():
    handler = sequence(httpx.Response(429, headers={"Retry-After": "120"}))
    session, sleeps = make_session(handler)

    with pytest.raises(ce.RateLimited) as excinfo:
        session.get(URL)
    assert excinfo.value.retry_after == 120.0
    assert len(handler.seen) == 1
    assert sleeps == []


# --- what is and is not retried ---------------------------------------------------


def test_wfs_getfeature_post_retried():
    handler = sequence(
        httpx.Response(502),
        httpx.Response(200, json={"type": "FeatureCollection", "features": []}),
    )
    session, _ = make_session(handler)

    result = download_wfs_data(WFS_URL, "layer-1", session)
    assert result["response"]["totalFeatures"] == 0
    assert [r.method for r in handler.seen] == ["POST", "POST"]


@pytest.mark.parametrize("failure", [httpx.Response(503), httpx.ConnectError("x")])
def test_export_creation_never_retried(failure):
    handler = sequence(failure)
    session, sleeps = make_session(handler)

    with pytest.raises(ce.ExportError):
        request_export(session, "1", "layer", "vector", "application/x-zipped-shp")
    assert len(handler.seen) == 1
    assert sleeps == []


# --- single download ----------------------------------------------------------------

JOB = {
    "url": f"{API_URL}exports/1/",
    "id": 1,
    "name": "job1",
    "state": "complete",
    "download_url": f"{API_URL}exports/1/download/",
}


class _BrokenStream(httpx.SyncByteStream):
    """Yields one chunk, then fails as a dropped connection would."""

    def __iter__(self):
        yield b"partial"
        raise httpx.ReadError("connection dropped")


def test_download_single_pass_streams_and_hashes(tmp_path):
    handler = sequence(httpx.Response(200, content=b"zipbytes"))
    session, _ = make_session(handler)

    result = JobResult(dict(JOB), session).download(str(tmp_path))

    assert len(handler.seen) == 1
    assert result.checksum == hashlib.sha256(b"zipbytes").hexdigest()
    assert result.file_size_bytes == len(b"zipbytes")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["job1.zip"]


def test_download_restarts_once_on_transport_error(tmp_path):
    handler = sequence(
        httpx.Response(200, stream=_BrokenStream()),
        httpx.Response(200, content=b"wholefile"),
    )
    session, _ = make_session(handler)

    result = JobResult(dict(JOB), session).download(str(tmp_path))

    assert len(handler.seen) == 2
    assert (tmp_path / "job1.zip").read_bytes() == b"wholefile"
    assert result.checksum == hashlib.sha256(b"wholefile").hexdigest()
    assert not (tmp_path / "job1.zip.part").exists()


def test_download_fails_after_second_transport_error_and_leaves_no_file(tmp_path):
    handler = sequence(
        httpx.Response(200, stream=_BrokenStream()),
        httpx.Response(200, stream=_BrokenStream()),
    )
    session, _ = make_session(handler)

    with pytest.raises(ce.TransportError):
        JobResult(dict(JOB), session).download(str(tmp_path))
    assert len(handler.seen) == 2
    assert list(tmp_path.iterdir()) == []


# --- batch download ----------------------------------------------------------------


def _job(job_id, error=None):
    job = MagicMock()
    job.id = job_id
    job.name = f"job{job_id}"
    job.downloaded = False
    job.status.state = "complete"
    if error:
        job.download.side_effect = error
    return job


def test_batch_continues_past_failure_and_raises_one_export_error(monkeypatch, tmp_path):
    sleeps = []
    monkeypatch.setattr("kapipy.content_manager.time.sleep", sleeps.append)
    good1, bad, good2 = _job(1), _job(2, ce.ServerError("boom")), _job(3)
    cm = ContentManager(None, None)

    with pytest.raises(ce.ExportError, match=r"1 of 3 .*job 2 \(job2\): boom"):
        cm.download(jobs=[good1, bad, good2], folder=str(tmp_path))

    good1.download.assert_called_once()
    good2.download.assert_called_once()
    assert isinstance(bad.download_error, ce.ServerError)
    assert sleeps == []  # no trailing sleep after the last job


def test_batch_sleeps_only_while_jobs_remain(monkeypatch, tmp_path):
    sleeps = []
    monkeypatch.setattr("kapipy.content_manager.time.sleep", sleeps.append)
    job = _job(1)
    states = iter(["processing", "complete"])
    type(job).status = property(lambda self: MagicMock(state=next(states)))

    ContentManager(None, None).download(jobs=[job], folder=str(tmp_path), poll_interval=5)

    assert sleeps == [5]
    job.download.assert_called_once()


@pytest.mark.parametrize("status", [502, 503, 504])
def test_5xx_retry_after_beyond_cap_raises_server_error_at_once(status):
    """A 502-504 asking for more than 60 s raises ServerError, not RateLimited."""
    handler = sequence(httpx.Response(status, headers={"Retry-After": "300"}))
    session, sleeps = make_session(handler)

    with pytest.raises(ce.ServerError) as excinfo:
        session.get(URL)
    assert not isinstance(excinfo.value, ce.RateLimited)
    assert excinfo.value.status == status
    assert excinfo.value.retry_after == 300.0
    assert len(handler.seen) == 1
    assert sleeps == []
