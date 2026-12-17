import csv
import hashlib
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import check_gemini_review as review


DRAFT = "泰中对照_Gemini初译.tsv"
ISSUES = "待Gemini终裁清单.tsv"
RESULT = "Gemini原声终裁结论.tsv"
EXTRA = "补充终裁清单.tsv"
T1, T2, T3 = "00:00:01,000", "00:00:02,000", "00:00:03,000"


def cue(start=T1, end=T2, level="D", kind="dialogue", text=""):
    return ["P001", start, end, "现场", kind, "未确认", "", "", text, level, ""]


def issue(code="G15", layer="现场", start=T1, end=T3):
    return [code, start, end, layer, "", "", "", "", "核对", "原声"]


def decision(code="G15", start=T1):
    return [code, start, "现场", "留空待核", "未确认", "", "", "", "D", "叠音"]


class ReviewChecks(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name)
        self.write(DRAFT, cue())
        self.write(ISSUES, issue())

    def write(self, name, *rows, extra=()):
        header = {DRAFT: review.DRAFT, RESULT: review.RESULT}.get(name, review.ISSUES)
        with (self.work / name).open("w", encoding="utf-8-sig", newline="") as stream:
            csv.writer(stream, delimiter="\t").writerows([[*header.split(), *extra], *rows])

    def test_one_window_two_cues_and_supplement(self):
        self.write(DRAFT, cue(text="[...]"), cue(T2, T3, "C", "lyric"))
        self.write(ISSUES, issue(layer="现场／剧集"), issue("G100"))
        self.write(EXTRA, issue("S01"))
        self.write(RESULT, decision("G15a"), decision("G15b", T2),
                   decision("G100"), decision("G100b", T2), decision("S01"))
        before = {p: p.read_bytes() for p in self.work.iterdir()}
        self.assertIn("必查 2 处", review.check(self.work))
        self.assertIn("终裁动作 5 条", review.check(self.work, final=True))
        self.assertEqual(before, {p: p.read_bytes() for p in self.work.iterdir()})

    def test_merged_window_requires_each_untranslated_cue(self):
        self.write(DRAFT, cue(), cue(T2, T3, "A", "song"))
        self.write(RESULT, decision("G15a"))
        with self.assertRaisesRegex(ValueError, "缺必查行"):
            review.check(self.work, final=True)

    def test_no_questions_for_decorative_screen_text(self):
        self.write(DRAFT, cue(level="B", kind="screen"))
        self.write(ISSUES)
        self.write(RESULT)
        self.assertIn("终裁清单 0 项", review.check(self.work, final=True))

    def test_partial_window_valid_for_existing_nonmandatory_cue(self):
        self.write(DRAFT, cue(level="B", text="好"))
        self.write(ISSUES, issue(start="00:00:01.380"))
        self.write(RESULT, decision())
        review.check(self.work, final=True)

    def test_version_is_checked_before_review(self):
        sha = hashlib.sha256((self.work / DRAFT).read_bytes()).hexdigest()
        review.check(self.work, sha256=sha.upper())
        self.write(DRAFT, cue(text="[...]"))
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            review.check(self.work, final=True, sha256=sha)

    def test_watch_list_independently_of_other_outputs(self):
        pending = self.work / "pending"
        pending.mkdir()
        with self.assertRaisesRegex(ValueError, "尚未发布"):
            review.wait_for_list(pending, 0)
        with patch.object(review.time, "sleep", side_effect=lambda _: self.write(ISSUES, issue())) as pause:
            self.work = pending
            review.wait_for_list(pending, 5)
            pause.assert_called_once()
        self.assertEqual([p.name for p in pending.iterdir()], [ISSUES])

    def test_same_start_and_layer_requires_source_row(self):
        self.write(DRAFT, cue(), cue(T1, T3))
        a, b = decision("G15a"), decision("G15b")
        self.write(RESULT, a, b)
        with self.assertRaisesRegex(ValueError, "初译行号"):
            review.check(self.work, final=True)
        self.write(RESULT, a + [2], b + [2], extra=["初译行号"])
        with self.assertRaisesRegex(ValueError, "缺必查行"):
            review.check(self.work, final=True)
        self.write(RESULT, a + [2], b + [3], extra=["初译行号"])
        self.assertIn("必查 2 处", review.check(self.work, final=True))

    def test_only_additions_may_omit_source_match(self):
        self.write(DRAFT, cue(level="A", text="好"))
        item = decision(start=T2)
        self.write(RESULT, item)
        with self.assertRaisesRegex(ValueError, "无法唯一匹配"):
            review.check(self.work, final=True)
        item[3], item[7], item[8] = "新增", "嗯", "A"
        self.write(RESULT, item)
        review.check(self.work, final=True)
        item[1] = T3
        self.write(RESULT, item)
        with self.assertRaisesRegex(ValueError, "问题窗不符"):
            review.check(self.work, final=True)

    def test_invalid_tables(self):
        for lines in ([issue(layer="剧集")], [issue(start="00:00:01,001")],
                      [issue(), issue()], [issue("G00")], [issue(start=T3)],
                      [issue(end="00:60:00,000")], [issue()[:-1]]):
            with self.subTest(lines=lines), self.assertRaises(ValueError):
                self.write(ISSUES, *lines)
                review.check(self.work)
        (self.work / ISSUES).write_text("编号\t层级\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "表头"):
            review.check(self.work)

    def test_unknown_missing_duplicate_or_wrong_time_decisions(self):
        self.write(EXTRA, issue("S01"))
        for lines in ([], [decision()], [decision("G150"), decision("S01")],
                      [decision(), decision(), decision("S01")], [decision(start=T3), decision("S01")]):
            with self.subTest(lines=lines), self.assertRaises(ValueError):
                self.write(RESULT, *lines)
                review.check(self.work, final=True)


if __name__ == "__main__":
    unittest.main()
