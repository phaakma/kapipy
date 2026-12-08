import pytest
import hashlib
from unittest.mock import MagicMock
import httpx
from kapipy.job_result import JobResult, DownloadResult, JobStatus
from kapipy.session_manager import SessionManager


@pytest.fixture
def mock_session():
    """Mocked SessionManager with get()."""
    return MagicMock()


@pytest.fixture
def sample_payload():
    """Minimal initial payload for JobResult."""
    return {
        "url": "https://example.com/job/123",
        "id": 123,
        "name": "test_job",
        "state": "complete",
        "progress": 100.0,
        "download_url": "https://example.com/download.zip",
    }


# -----------------------------------------------------------------------------
# DownloadResult Tests
# -----------------------------------------------------------------------------

def test_downloadresult_repr_and_str():
    dr = DownloadResult(
        folder="/tmp",
        filename="data.zip",
        file_path="/tmp/data.zip",
        file_size_bytes=1234,
        download_url="https://example.com/dl.zip",
        final_url="https://cdn.example.com/dl.zip",
        job_id=42,
        completed_at=1000000.0,
        checksum="abc123",
    )

    assert "DownloadResult" in repr(dr)
    assert "data.zip" in repr(dr)
    assert "job id: 42" in str(dr)
    assert "/tmp/data.zip" in str(dr)


# -----------------------------------------------------------------------------
# JobStatus Tests
# -----------------------------------------------------------------------------

def test_jobstatus_repr():
    js = JobStatus(state="processing", progress=42.5)
    assert repr(js) == "JobStatus(state='processing', progress=42.5)"


# -----------------------------------------------------------------------------
# JobResult Initialization and Properties
# -----------------------------------------------------------------------------

def test_jobresult_properties(sample_payload, mock_session):
    job = JobResult(sample_payload, mock_session)

    job_string = str(job)
    job_repr = repr(job)
    job_dict = job.to_dict()

    assert job.id == 123
    assert job.name == "test_job"
    assert job.download_url == "https://example.com/download.zip"
    assert isinstance(job.status, JobStatus)
    assert "JobResult" in job_string
    assert "complete" in job_repr
    assert job_dict["id"] == 123


# -----------------------------------------------------------------------------
# JobResult.output()
# -----------------------------------------------------------------------------

def test_output_completes_immediately(sample_payload, mock_session):
    job = JobResult(sample_payload, mock_session)
    result = job.output()
    assert result["state"] == "complete"


def test_output_times_out(sample_payload, mock_session):
    sample_payload["state"] = "processing"
    job = JobResult(sample_payload, mock_session, poll_interval=0.01, timeout=0.02)

    # Simulate no state change
    mock_session.get.return_value = {"state": "processing"}

    with pytest.raises(TimeoutError):
        job.output()


def test_output_fails(sample_payload, mock_session):
    sample_payload["state"] = "error"
    job = JobResult(sample_payload, mock_session)

    with pytest.raises(RuntimeError):
        job.output()


# -----------------------------------------------------------------------------
# JobResult.download()
# -----------------------------------------------------------------------------

def test_download_success(sample_payload, tmp_path):
    """One streamed GET through the session, following the redirect to file storage."""
    seen = []

    def handler(request):
        seen.append(request)
        if request.url.host == "example.com":
            return httpx.Response(302, headers={"Location": "https://cdn.example.net/file.zip"})
        return httpx.Response(200, content=b"filecontent")

    session = SessionManager(
        api_key="dummy-key",
        api_url="https://example.com/api/",
        service_url="https://example.com/",
        wfs_url="https://example.com/wfs/",
        transport=httpx.MockTransport(handler),
    )
    job = JobResult(sample_payload, session)

    result = job.download(folder=str(tmp_path))

    assert isinstance(result, DownloadResult)
    assert result.filename == "test_job.zip"
    assert result.file_size_bytes == len(b"filecontent")
    assert result.final_url == "https://cdn.example.net/file.zip"
    assert job.downloaded
    assert result.checksum == hashlib.sha256(b"filecontent").hexdigest()
    with open(result.file_path, "rb") as f:
        assert f.read() == b"filecontent"
    assert [r.url.host for r in seen] == ["example.com", "cdn.example.net"]
    assert "Authorization" not in seen[1].headers


def test_download_raises_no_download_url(sample_payload, mock_session):
    sample_payload.pop("download_url", None)
    job = JobResult(sample_payload, mock_session)
    job._last_response["state"] = "complete"

    with pytest.raises(ValueError):
        job.download(folder="/tmp")
