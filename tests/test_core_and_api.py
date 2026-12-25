import os
import threading
import time
from unittest.mock import MagicMock, patch

import pytest

from kobodl import actions
from kobodl.app import app as flask_app
from kobodl.downloader import DownloadManager
from kobodl.globals import Globals
from kobodl.kobo import DownloadCancelledException, Kobo
from kobodl.settings import Settings, User


@pytest.fixture
def temp_settings(tmp_path):
    cfg = tmp_path / "kobodl.json"
    settings = Settings(str(cfg))
    settings.Preferences.output_dir = str(tmp_path / "downloads")
    settings.SavePreferences()
    Globals.Settings = settings
    Globals.Debug = False
    yield settings
    Globals.Settings = None


def test_settings_preferences_roundtrip(temp_settings):
    temp_settings.Preferences.format_str = "{Author}/{Title}"
    temp_settings.Preferences.concurrency = 3
    temp_settings.Preferences.tag_audiobooks = False
    temp_settings.SavePreferences()

    reloaded = Settings(temp_settings.SettingsFilePath)
    assert reloaded.Preferences.format_str == "{Author}/{Title}"
    assert reloaded.Preferences.concurrency == 3
    assert reloaded.Preferences.tag_audiobooks is False


def test_audiobook_download_progress_and_resume(tmp_path, temp_settings):
    user = User(
        Email="test@example.com",
        DeviceId="dev1",
        AccessToken="tok",
        RefreshToken="ref",
        UserId="uid",
        UserKey="ukey",
    )
    kobo = Kobo(user)
    out_dir = str(tmp_path / "My Audiobook")
    os.makedirs(out_dir, exist_ok=True)
    # Pre-create part 1 (already renamed with chapter title) to verify resume skips it
    part1 = os.path.join(out_dir, "1 - Intro.mp3")
    with open(part1, "wb") as f:
        f.write(b"EXISTING_AUDIO_BYTES")

    manifest_resp = MagicMock()
    manifest_resp.raise_for_status.return_value = None
    manifest_resp.json.return_value = {
        "Spine": [
            {"Id": 0, "Url": "https://cdn.example.com/part1.mp3", "FileExtension": "mp3"},
            {"Id": 1, "Url": "https://cdn.example.com/part2.mp3", "FileExtension": "mp3"},
        ],
        "Navigation": [
            {"PartId": 0, "Title": "Intro"},
            {"PartId": 1, "Title": "Chapter One"},
        ],
    }

    part2_resp = MagicMock()
    part2_resp.raise_for_status.return_value = None
    part2_resp.headers = {"Content-Length": "10"}
    part2_resp.iter_content.return_value = [b"12345", b"67890"]

    requested_urls = []

    def fake_get(url, headers=None, stream=False):
        requested_urls.append(url)
        if "manifest" in url:
            return manifest_resp
        return part2_resp

    events = []
    with patch.object(kobo.Session, "get", side_effect=fake_get):
        titles = kobo._Kobo__DownloadAudiobook(
            "https://storedownloads.kobo.com/manifest",
            out_dir,
            progress_cb=events.append,
        )

    assert titles == {0: "Intro", 1: "Chapter One"}
    # Part 1 was skipped (already exists); only manifest + part 2 were requested
    assert requested_urls == [
        "https://storedownloads.kobo.com/manifest",
        "https://cdn.example.com/part2.mp3",
    ]
    part2_path = os.path.join(out_dir, "2.mp3")
    assert os.path.isfile(part2_path)
    with open(part2_path, "rb") as f:
        assert f.read() == b"1234567890"
    assert any(e.get("percent") == 100.0 for e in events)


def test_audiobook_download_cancellation(tmp_path, temp_settings):
    user = User(Email="test@example.com", DeviceId="dev1", AccessToken="tok", RefreshToken="ref")
    kobo = Kobo(user)
    out_dir = str(tmp_path / "Cancelled Audiobook")
    cancel = threading.Event()
    cancel.set()

    with pytest.raises(DownloadCancelledException):
        kobo._Kobo__DownloadAudiobook(
            "https://storedownloads.kobo.com/manifest",
            out_dir,
            cancel_event=cancel,
        )


def test_is_book_downloaded_checks_marker(tmp_path):
    ab_dir = tmp_path / "Audio"
    ab_dir.mkdir()
    # Empty folder is not downloaded
    assert not actions.IsBookDownloaded(str(ab_dir), True)
    # Folder with an in-progress .downloading file is not complete
    (ab_dir / "01.mp3.downloading").write_bytes(b"partial")
    assert not actions.IsBookDownloaded(str(ab_dir), True)
    # Marker marks it complete
    (ab_dir / actions.AUDIOBOOK_COMPLETE_MARKER).write_text("rev-123", encoding="utf-8")
    assert actions.IsBookDownloaded(str(ab_dir), True)


def test_download_manager_lifecycle(temp_settings, tmp_path):
    user = User(
        Email="reader@example.com",
        DeviceId="dev1",
        AccessToken="tok",
        RefreshToken="ref",
        UserId="u1",
        UserKey="key1",
    )
    temp_settings.UserList.users.append(user)
    temp_settings.Save()

    dm = DownloadManager(max_workers=1)
    expected_out = str(tmp_path / "downloads" / "Author - Book")

    def fake_get_book(*args, **kwargs):
        cb = kwargs.get("progress_cb")
        if cb:
            cb({"stage": "downloading", "part": 1, "total_parts": 2, "percent": 50.0, "message": "Part 1/2"})
            cb({"stage": "tagging", "percent": 98.0, "message": "Writing ID3 chapter tags..."})
        return expected_out

    with patch("kobodl.actions.GetBookOrBooks", side_effect=fake_get_book):
        job = dm.enqueue(user, "rev-1", "My Audiobook", "Author", audiobook=True)
        # Enqueueing same active item deduplicates
        same = dm.enqueue(user, "rev-1", "My Audiobook", "Author", audiobook=True)
        assert same.id == job.id

        deadline = time.time() + 5
        while time.time() < deadline:
            jobs = dm.list_jobs()
            if jobs and jobs[0]["status"] == "completed":
                break
            time.sleep(0.05)

        jobs = dm.list_jobs()
        assert len(jobs) == 1
        assert jobs[0]["status"] == "completed"
        assert jobs[0]["percent"] == 100.0
        assert jobs[0]["output_path"] == expected_out

        removed = dm.clear_finished()
        assert removed == 1
        assert dm.list_jobs() == []
    dm.shutdown()


def test_flask_gui_and_api_routes(temp_settings):
    client = flask_app.test_client()

    # Main desktop GUI HTML
    r = client.get("/")
    assert r.status_code == 200
    assert b"Kobo Book &amp; Audiobook Downloader" in r.data

    # Legacy smoke test route still works
    r = client.get("/user")
    assert r.status_code == 200

    # Settings API
    r = client.get("/api/settings")
    assert r.status_code == 200
    data = r.get_json()
    assert "preferences" in data
    assert "preview_audiobook" in data

    # Update settings API
    r = client.put("/api/settings", json={"format_str": "{Author}/{Title}", "tag_audiobooks": True})
    assert r.status_code == 200
    assert r.get_json()["preferences"]["format_str"] == "{Author}/{Title}"

    # Invalid format string rejected cleanly
    r = client.put("/api/settings", json={"format_str": "{UnknownPlaceholder}"})
    assert r.status_code == 400

    # Users & downloads endpoints
    assert client.get("/api/users").get_json()["users"] == []
    assert client.get("/api/downloads").get_json()["jobs"] == []

    # Open-path endpoint creates missing output_dir when requested
    out_dir = temp_settings.Preferences.output_dir
    assert not os.path.exists(out_dir)
    with patch("kobodl.app._open_in_file_manager") as mock_open:
        r = client.post("/api/open-path", json={"path": out_dir, "create_if_missing": True})
        assert r.status_code == 200
        assert os.path.isdir(out_dir)
        mock_open.assert_called_once_with(os.path.normpath(os.path.abspath(out_dir)))


def test_default_output_dir_in_documents():
    from kobodl.settings import _default_output_dir

    default_dir = _default_output_dir()
    assert default_dir.endswith("Kobo Downloads")
    assert "Documents" in default_dir or os.path.dirname(default_dir) == os.path.expanduser("~")
