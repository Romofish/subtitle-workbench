"""Keep completed downloads scoped to their source and anonymous voice evidence auditable."""
import json
from pathlib import Path

import pytest
from fastapi import HTTPException

from app import studio


@pytest.mark.parametrize(("url", "origin"), [
    ("https://ch3plus.com/v/259146", "CH3+"),
    ("https://www.youtube.com/watch?v=7WbgUplUHWE", "YouTube"),
])
def test_download_source_to_analysis(tmp_path, monkeypatch, url, origin):
    monkeypatch.setenv("SUBTITLE_DATA_DIR", str(tmp_path))
    # Stub only the remote downloader and dependency discovery.
    monkeypatch.setattr(studio, "ROOT", tmp_path)
    ch3 = tmp_path / ".runtime/ch3-downloader/Scripts/python.exe"
    ch3.parent.mkdir(parents=True)
    ch3.touch()
    def download(args, env, **kwargs):
        archive = Path(env["YOUTUBE_DOWNLOAD_DIR"])
        assert args[-1] == url
        if origin == "CH3+":
            assert args[0] == str(ch3) and "--url" in args
        else:
            assert Path(args[3]).name == "downloader.py"
        folder = archive / "一个节目"
        folder.mkdir()
        path = folder / "sample.mkv"
        path.write_bytes(b"fixture")
        path.with_suffix(".sources.json").write_text(json.dumps({
            "download": {"status": "completed"}, "media": {"path": str(path)}}))
    monkeypatch.setattr(studio.subprocess, "run", download)
    monkeypatch.setattr(studio.media, "probe", lambda _: dict(duration_ms=15000,
        streams=[dict(index=0,codec_type="video"),dict(index=2,codec_type="audio")]))
    monkeypatch.setattr(studio.studio_audio, "settings", lambda *args: {"ready":True})
    queued = studio.download(studio.Download(url=url))
    assert queued["origin"] == origin and queued["status"] == "queued"
    assert studio.run_download()
    item = studio.source(queued["id"])
    assert item["status"] == "ready" and item["tracks"][0]["index"] == 2
    with pytest.raises(HTTPException) as error:
        studio.analyze(item["id"], studio.Options(audio_track=0))
    assert error.value.status_code == 422
    task = studio.analyze(item["id"], studio.Options(audio_track=2))
    assert task["studio"]["source_id"] == item["id"]
    studio.asr.cancel(task["task_id"])
    assert Path(item["_path"]).is_file()


def test_failed_download_does_not_select_unrelated_media(tmp_path, monkeypatch):
    monkeypatch.setenv("SUBTITLE_DATA_DIR", str(tmp_path))
    other = tmp_path / "other.mkv"
    other.write_bytes(b"unrelated")
    def download(args, env, **kwargs):
        (Path(env["YOUTUBE_DOWNLOAD_DIR"]) / "sample.sources.json").write_text(json.dumps({
            "download":{"status":"completed"},"media":{"path":str(other)}}))
    monkeypatch.setattr(studio.subprocess, "run", download)
    record = studio.download(studio.Download(url="https://youtu.be/7WbgUplUHWE"))
    studio.run_download()
    assert studio.source(record["id"])["status"] == "failed"
    with pytest.raises(HTTPException):
        studio.provider("https://www.youtube.com.invalid/watch?v=x")


def test_handoff_requires_reviewed_identity(monkeypatch):
    row = {"segment_id":"a","start_ms":0,"end_ms":800,"speaker":"","review_status":"reviewed","deleted":False}
    monkeypatch.setattr(studio, "read_project", lambda _: {"segments":[row]})
    with pytest.raises(HTTPException) as error:
        studio.handoff("fixture")
    assert error.value.status_code == 409
    row.update(speaker="访谈嘉宾", review_status="needs_review")
    with pytest.raises(HTTPException) as error:
        studio.handoff("fixture")
    assert error.value.status_code == 409
