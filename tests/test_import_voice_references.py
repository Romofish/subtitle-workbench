import csv
import importlib.util
import json
import os
from contextlib import closing
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


@unittest.skipUnless(importlib.util.find_spec("fastapi"), "Use the Studio Python environment")
class VoiceReferenceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.data = self.root / "studio"
        self.enterContext(patch.dict(os.environ, SUBTITLE_DATA_DIR=str(self.data)))
        self.enterContext(patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "scripts"), *sys.path]))
        import import_voice_references as importer
        self.tool = importer
        self.enterContext(patch.object(importer.voices, "current_model", return_value="test-model"))
        self.enterContext(patch.object(importer.voices, "aligned_pcm", side_effect=self.audio))
        self.encoder = self.enterContext(patch.object(importer.subprocess, "run"))
        self.encoder.return_value.stdout = b"[[0.6, 0.8]]"

    @staticmethod
    def audio(media, *, cache_dir):
        pcm = cache_dir / "test.pcm"
        pcm.write_bytes(bytes(32 * 100) + b"\x00\x01" * 48000 + bytes(32 * 100))
        return pcm

    def sheet(self, name="Lena", extra="", **changes):
        folder = self.root / name
        work = folder / "中文字幕制作" / "工作稿"
        work.mkdir(parents=True, exist_ok=True)
        video = folder / "original.mkv"
        video.write_bytes(name.encode())
        manifest = {"media": {"path": str(video), "sha256": self.tool.digest(video),
                              "tracks": {"audio": [{"index": 1}]}}}
        video.with_suffix(".sources.json").write_text(json.dumps(manifest), encoding="utf-8")
        ass = work.parent / "字幕校对" / "manual.ass"
        ass.parent.mkdir(exist_ok=True)
        ass.write_text("[Script Info]\nPlayResX: 1920\nPlayResY: 1080\n[Events]\n"
                       "Format: Layer, Start, End, Style, Name, Text\n"
                       f"Dialogue: 0,0:00:00.00,0:00:03.20,{name},{name},你好\n"
                       "Dialogue: 1,0:00:00.50,0:00:01.50,OnScreenText,花字,你好\n"
                       + extra, encoding="utf-8")
        data = {"原片": video.name, "发声者": name, "校对ASS的SHA256": self.tool.digest(ass),
                "起点ms": 100, "终点ms": 3100, "起点": "00:00.100", "终点": "00:03.100", "音轨序号": 1,
                "用途": "声纹比对候选", "语气与节奏": "  轻快 ", "状态": "已回听，未登记"} | changes
        table = work / "list.tsv"
        with table.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(data), delimiter="\t")
            writer.writeheader()
            writer.writerow(data)
            writer.writerow(data | {"用途": "语气示例", "起点ms": 50, "终点ms": 250})
        return table

    def test_dry_run_checks_candidates_without_opening_or_caching_in_studio(self):
        self.tool.run([self.sheet()], expect_performer_count=1)
        self.assertEqual(self.encoder.call_args.kwargs["input"], b"[[100, 3100]]")
        self.assertFalse(self.data.exists())
        self.assertFalse(Path(self.encoder.call_args.args[0][-1]).exists())

    def test_metadata_and_speaker_fail_closed(self):
        invalid = [
            {"发声者": "Miu"}, {"发声者": "未确认"}, {"状态": "待回听"}, {"用途": "语气示例"},
            {"起点ms": -1}, {"起点ms": 1800}, {"起点ms": 200}, {"终点ms": 30101},
            {"终点ms": 3201, "终点": "00:03.201"}, {"校对ASS的SHA256": "bad"},
            {"原片": "../original.mkv"}, {"音轨序号": 0}, {"语气与节奏": " "},
            {"extra": "Dialogue: 0,0:00:00.55,0:00:01.05,Offscreen,采访者,嗯"},
        ]
        for changes in invalid:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.tool.run([self.sheet(**changes)], apply=True)
        with self.assertRaises(ValueError):
            self.tool.run([self.sheet()], apply=True, expect_performer_count=2)
        table = self.sheet()
        (table.parents[2] / "original.mkv").write_bytes(b"swapped")
        with self.assertRaisesRegex(ValueError, "下载记录"):
            self.tool.run([table], apply=True)
        self.assertFalse(self.data.exists())
        self.encoder.assert_not_called()

    def test_no_insert_when_audio_or_model_invalid(self):
        for response in [b"[null]", b"[]", b"[[0,0]]", b"[[NaN]]"]:
            with self.subTest(response=response), self.assertRaises(ValueError):
                self.encoder.return_value.stdout = response
                self.tool.run([self.sheet()], apply=True)
        self.assertFalse(self.data.exists())

    def test_apply_preserves_manual_tone_and_links_by_media_and_track(self):
        sheets = [self.sheet(), self.sheet("Miu")]
        with closing(self.tool.voices.library()) as db, db:
            media = {"sha256": self.tool.digest(sheets[0].parents[2] / "original.mkv"), "selected_audio_track": 1}
            db.execute("INSERT INTO projects VALUES ('pid','test','now',?)", (json.dumps({"media": media}),))
        self.tool.run(sheets, apply=True, expect_performer_count=1)
        with closing(self.tool.voices.library()) as db, db:
            first, second = db.execute("SELECT * FROM studio_voice_samples ORDER BY performer").fetchall()
            self.assertEqual((first["performer"], first["tone"], first["project_id"]), ("Lena", "轻快", "pid"))
            self.assertEqual(first["pcm"], b"\x00\x01" * 48000)
            self.assertEqual(json.loads(first["vector"]), [.6, .8])
            self.assertEqual(second["project_id"], "archive:" + second["media_sha"])
            db.execute("UPDATE studio_voice_samples SET tone='已手修' WHERE performer='Lena'")
        self.tool.run(sheets, apply=True)
        voices = self.tool.voices.samples()
        self.assertEqual(len(voices), 2)
        self.assertEqual(voices[0]["id"], first["id"])
        self.assertEqual(voices[0]["tone"], "已手修")

    def test_conflict_rolls_back_whole_import(self):
        lena, miu = self.sheet(), self.sheet("Miu")
        self.tool.run([miu], apply=True)
        with closing(self.tool.voices.library()) as db, db:
            db.execute("UPDATE studio_voice_samples SET performer='Ann'")
        with self.assertRaisesRegex(ValueError, "冲突"):
            self.tool.run([lena, miu], apply=True)
        self.assertEqual([s["performer"] for s in self.tool.voices.samples()], ["Ann"])


if __name__ == "__main__":
    unittest.main()
