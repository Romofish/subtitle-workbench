import pytest
from fastapi import HTTPException

from app import studio_gemini as gemini, studio_scene_planner as planner
from app.studio_gemini_reference import confirmed_speaker, thai_reference
from app import studio_watch as watch


def test_dot_report_roundtrip(monkeypatch, tmp_path):
    monkeypatch.setenv("SUBTITLE_DATA_DIR", str(tmp_path))
    report = watch.Report(content="2026-11-29 继续使用现有模型\n泰文访谈 ภาษาไทย")
    assert watch.import_report(report)["imported"]
    assert not watch.import_report(report)["imported"]
    result = watch.overview()
    assert [row["content"] for row in result["reports"]] == [report.content]
    assert sum(result["ref_chars"]) == 904
    assert len(result["baseline"]) == 4


def test_suggest_scenes_uses_current_thai_and_rejects_stale_plan(monkeypatch):
    project = {
        "language": "th", "media": {"duration_ms": 200000, "sha256": "x", "selected_audio_track": 1},
        "segments": [
            {"segment_id": "abc", "start_ms": 95000, "end_ms": 101000, "review_status": "reviewed",
             "speaker": "Miu", "addressee": "Lena", "source_text": "ไปค่ะ\n手写中文", "zh_text": "旧译"},
            {"segment_id": "def", "start_ms": 150000, "end_ms": 153000, "review_status": "needs_review",
             "speaker": "猜测的人名", "source_text": "สวัสดี", "zh_text": "人工译文"},
        ],
    }
    monkeypatch.setattr(planner, "read_project", lambda pid: project)
    monkeypatch.setattr(gemini, "read_project", lambda pid: project)

    def infer(data):
        assert data["turns"] == [
            {"start_ms": 95000, "end_ms": 101000, "speaker": "Miu", "th": "ไปค่ะ"},
            {"start_ms": 150000, "end_ms": 153000, "th": "สวัสดี"},
        ]
        assert gemini.planning_material("episode")["turns"] == data["turns"]
        return [{"start_ms": 0, "title": "出发"}, {"start_ms": 100000, "title": "下一站"}]

    monkeypatch.setattr(planner, "request_chapters", infer)
    proposal = planner.propose("episode")
    assert not proposal["confirmed"] and proposal["chapters"][1]["start_ms"] == 101000
    assert "gemini_plan" not in project

    def edit_during_inference(data):
        result = infer(data)
        project["segments"][0]["review_status"] = "needs_review"
        return result

    monkeypatch.setattr(planner, "request_chapters", edit_during_inference)
    with pytest.raises(HTTPException) as stale:
        planner.propose("episode")
    assert stale.value.status_code == 409


@pytest.mark.parametrize(("source", "reference"), [
    ("[Lena] ไปค่ะ（先走吧）\n汉字译文", "ไปค่ะ"),
    ("[Miu]: ไปค่ะ EN: Let's go", "ไปค่ะ"),
    ("ไทย: สวัสดีค่ะ | 中文：你好", "สวัสดีค่ะ"),
    ("<v Miu>เจอกันที่ Bangkok</v><br/>英文译稿", "เจอกันที่ Bangkok"),
    ("ผู้พูด: รอ / ค่ะ / 中文初译", "รอ / ค่ะ"),
    ("เวลา 12:30 ค่ะ", "เวลา 12:30 ค่ะ"),
    ("[หัวเราะ / คุยซ้อน]", ""),
    ("〔未辨出可靠台词〕", ""),
    ("助理猜测的一句ไปค่ะ", ""),
])
def test_export_projects_only_thai_dialogue(source, reference):
    assert thai_reference({"source_text": source}) == reference
    assert thai_reference({"kind": "screen", "source_text": source}) == ""


def test_confirmed_speaker_uses_the_reviewed_turn():
    assert confirmed_speaker({"speaker": "Sam", "review_status": "reviewed"}) == "Sam"
    assert confirmed_speaker({"speaker": "工作人员", "review_status": "reviewed"}) == "工作人员"
    for label in ["SPEAKER_00", "声音 A", "S01", "疑似 Lena", "未确认"]:
        assert not confirmed_speaker({"speaker": label, "review_status": "reviewed"})
    assert not confirmed_speaker({"speaker": "Lena", "review_status": "needs_review"})
