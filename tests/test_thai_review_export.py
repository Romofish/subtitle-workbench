import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class ThaiReviewExportTests(unittest.TestCase):
    def test_overlapping_card_and_reply_keep_independent_bookmark_indices(self):
        fields = ["原片起点", "原片终点", "类别", "说话人", "中文", "备注", "书签", "ASS排版"]
        records = [
            ["00:00:03,025", "00:00:04,200", "dialogue", "Lena", "养啊。", "", "核对回答", r"{\an8}"],
            ["00:00:01,000", "00:00:04,000", "screen", "未确认", "你家养鱼吗？", "字卡", "", ""],
            ["00:00:05,000", "00:00:06,000", "dialogue", "未确认", "", "缺译", "", ""],
        ]
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            table = folder / "泰中对照.tsv"
            with table.open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.writer(stream, delimiter="\t")
                writer.writerow(fields)
                writer.writerows(records)
            dest = folder / "新校对稿"
            command = [sys.executable, str(ROOT / "scripts/export_thai_review.py"), str(table),
                       "--duration", "00:00:06,500", "--name", "片段", "--out-dir", str(dest)]
            subprocess.run(command, check=True, capture_output=True)
            srt = (dest / "片段.srt").read_text(encoding="utf-8-sig")
            ass = (dest / "片段.ass").read_text(encoding="utf-8-sig")
            self.assertIn("00:00:03,025 --> 00:00:04,200\n养啊。", srt)
            self.assertNotIn("养鱼吗", srt)
            self.assertIn("0:00:03.03,0:00:04.20,Lena,Lena,0,0,0,,", ass)
            self.assertIn(r"{\an8}养啊。", ass)
            for ext, ms, idx in [("srt", 3025, 0), ("ass", 3030, 1)]:
                path = dest / f"片段.{ext}.SE.bookmarks"
                marks = json.loads(path.read_text(encoding="utf-8-sig"))["bookmarks"]
                self.assertEqual(marks, [dict(ms=ms, idx=idx, txt="核对回答")])
            self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)


if __name__ == "__main__":
    unittest.main()
