from contextlib import closing
import json

import httpx
import pytest

from app import studio_draft_gemini, studio_drafts, studio_gemini_api, studio_knowledge, studio_mt
from app.store import connect, create_project, read_project


@pytest.fixture
def make_project(tmp_path, monkeypatch):
    monkeypatch.setenv("SUBTITLE_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DASHSCOPE_API_KEY", "offline-test-key")
    monkeypatch.setenv("GEMINI_API_KEY", "offline-test-key")
    monkeypatch.setattr(studio_knowledge, "relevant_knowledge", lambda *args, **kwargs: [])

    def make(count, repeats=1):
        cues = [dict(segment_id=f"cue-{n}", start_ms=n * 1000, end_ms=n * 1000 + 850,
                     source_text=f"สวัสดีค่ะวันนี้เป็นยังไงบ้าง {n} " + "แล้วเจอกันนะคะ " * repeats,
                     speaker="", review_status="unreviewed", zh_text="")
                for n in range(1, count+1)]
        return create_project(dict(project_id="recovery", name="Thai recovery fixture",
                                   document_revision=1, updated_at="now", segments=cues,
                                   track={"source_type":"human_import", "language":"th"}))
    return make


def mock_transport(monkeypatch, respond):
    client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kwargs: client(transport=httpx.MockTransport(respond), **kwargs))


def qwen_reply(text, finish="stop"):
    return httpx.Response(200, json={"choices":[{"message":{"content":text}, "finish_reason":finish}]})


def qwen_targets(text):
    return [int(marker["xml_id"] or marker["bracket_id"]) for marker in studio_drafts.CUE_MARKER.finditer(text)
            if not (marker["xml_close"] or marker["bracket_close"])]


def qwen_lines(numbers):
    return "\n".join(f"<s{n:03d}>第{n}句</s{n:03d}>" for n in reversed(numbers))


def run_draft(mode="primary"):
    result = studio_drafts.start("recovery", studio_drafts.Choose(provider="qwen_plus", mode=mode))
    assert result["state"] == "queued"
    assert studio_drafts.run_one()
    return studio_drafts.drafts("recovery")


def test_qwen_long_context_recovers_input_and_output_limits(make_project, monkeypatch):
    project = make_project(161, repeats=21)
    calls = []
    sizes = []

    def respond(request):
        payload = json.loads(request.content)
        target_text = payload["messages"][0]["content"]
        assert studio_drafts.token_estimate(target_text + json.dumps(payload["translation_options"], ensure_ascii=False)) <= studio_drafts.MT_TOKEN_BUDGET
        numbers = qwen_targets(target_text)
        assert 0 < len(numbers) <= studio_drafts.MT_TARGET_LIMIT
        calls.append(numbers)
        sizes.append(len(request.content))
        if len(calls) == 1:
            return httpx.Response(400, json={"error":{"code":"context_length_exceeded"}})
        if len(calls) == 2:
            return qwen_reply(qwen_lines(numbers[:1]), "length")
        return qwen_reply(qwen_lines(numbers))

    mock_transport(monkeypatch, respond)
    result = run_draft()
    assert len(calls[0]) > len(calls[1]) > len(calls[2]) > 0
    assert set(calls[2]) < set(calls[1]) < set(calls[0])
    assert sizes[0] > sizes[1] > sizes[2]
    assert result["state"] == "completed" and result["remaining_numbers"] == []
    assert {row["number"]:row["zh"] for row in result["values"].values()} == {n:f"第{n}句" for n in range(1, 162)}
    assert read_project("recovery") == project


def test_qwen_broken_numbering_keeps_good_rows_and_resumes_only_missing(make_project, monkeypatch):
    project = make_project(161)
    first_drafts = studio_drafts.draft_script(project)[:60]
    with closing(connect()) as conn:
        studio_drafts.tables(conn)
        studio_drafts.write_turns(conn, "recovery", "qwen_plus",
                                 [(line.sid, line.signature, f"旧稿{line.number}") for line in first_drafts])

    calls = []
    rescued = set()
    missed = 62
    single_ids = {cue["source_text"].strip():n for n, cue in enumerate(project["segments"], 1)}
    resume = False

    def respond(request):
        target_text = json.loads(request.content)["messages"][0]["content"]
        numbers = qwen_targets(target_text)
        calls.append(numbers or [single_ids[target_text]])
        if not resume and len(calls) == 1:
            assert numbers[0] == 61 and len(numbers) <= studio_drafts.MT_TARGET_LIMIT
            rescued.update((numbers[0], numbers[len(numbers)//2], numbers[-1]))
            valid = "\n".join(f"<s{n:03d}>保留{n}</s{n:03d}>" for n in sorted(rescued, reverse=True))
            wrong = f"<s{missed:03d}>重复译文</s{missed:03d}>\n" * 68
            wrong += f"<s{numbers[2]:03d}>结束编号错误</s{numbers[3]:03d}>\n"
            response = wrong + valid
            assert len(list(studio_drafts.CUE_MARKER.finditer(response))) == 144
            return qwen_reply(response)
        if numbers and target_text.startswith("[") and missed in numbers:
            # A complete foreign ID invalidates this repair block, including its plausible-looking lines.
            return qwen_reply(qwen_lines(numbers) + "\n<s999>错误编号</s999>")
        if not numbers:
            n = single_ids[target_text]
            return qwen_reply(target_text if n == missed and not resume else f"第{n}句")
        return qwen_reply(qwen_lines(numbers))

    mock_transport(monkeypatch, respond)
    partial = run_draft()
    assert partial["state"] == "partial" and partial["remaining_numbers"] == [missed]
    assert all(n > 60 for batch in calls for n in batch)
    assert not any(rescued.intersection(batch) for batch in calls[1:])
    expected = {n: f"第{n}句" for n in range(61, 162)}
    expected.update({n: f"旧稿{n}" for n in range(1, 61)})
    expected.update({n: f"保留{n}" for n in rescued})
    assert {row["number"]:row["zh"] for row in partial["values"].values()} == {
        n: zh for n, zh in expected.items() if n != missed}

    resume = True
    calls.clear()
    completed = run_draft()
    # Preserve the original number even though there is now only one untranslated row.
    assert calls == [[missed]]
    assert completed["state"] == "completed" and completed["remaining_numbers"] == []
    assert {row["number"]:row["zh"] for row in completed["values"].values()} == expected
    assert read_project("recovery") == project


def test_gemini_reduces_context_and_recovers_invalid_json_keys(make_project, monkeypatch):
    project = make_project(36, repeats=15)
    calls = {}

    def respond(request):
        payload = json.loads(request.content)
        schema = payload["generationConfig"]["responseJsonSchema"]
        targets = tuple(schema["required"])
        context = json.loads(payload["contents"][0]["parts"][0]["text"])["turns"]
        assert tuple(row["id"] for row in context if row.get("target")) == targets
        assert len(targets) <= studio_draft_gemini.TARGET_LIMIT
        assert targets not in calls
        calls[targets] = len(context) - len(targets)

        reply = json.dumps({tag:f"第{int(tag[1:])}句" for tag in reversed(targets)}, ensure_ascii=False)
        finish = "STOP"
        if targets[0] == "s001" and len(targets) > 10:
            return httpx.Response(413)
        if targets[0] == "s001" and len(targets) > 5:
            finish = "MAX_TOKENS"
        elif targets[0] == "s001" and len(targets) > 1:
            reply = '{"s001":"重号一","s001":"重号二","s999":"串号"}'
        return httpx.Response(200, json={"candidates":[{"finishReason":finish,
                                                        "content":{"parts":[{"text":reply}]}}]})

    mock_transport(monkeypatch, respond)
    result = run_draft("gemini")
    batches = sorted((tags for tags in calls if tags[0] == "s001"), key=len, reverse=True)
    assert len(batches) >= 3 and len(batches[0]) > 10 and len(batches[-1]) == 1
    assert calls[batches[-1]] < calls[batches[0]]
    assert result["state"] == "completed" and result["remaining_numbers"] == []
    assert {row["number"]:row["zh"] for row in result["values"].values()} == {n:f"第{n}句" for n in range(1, 37)}
    assert read_project("recovery") == project
