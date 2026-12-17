import csv
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import prepare_codex_stage1 as stage


def person(tag="Series", name="Patcha", alias="Phatcha", note="已核写法"):
    return dict(id=tag + name, kind="person", tags=[tag], source=name, target=name,
                aliases=[alias, "พัชชา"], markdown="- **资料**　角色身份", handoff_note=note)


class DispatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.episode = Path(tmp.name) / "节目 [EP.7] รัก"
        self.work = self.episode / "中文字幕制作" / "工作稿"
        self.work.mkdir(parents=True)
        self.draft = self.work / "泰中对照_Gemini初译.tsv"
        with self.draft.open("w", encoding="utf-8-sig", newline="") as stream:
            csv.writer(stream, delimiter="\t").writerows([
                stage.review.DRAFT.split(),
                ["P001", "00:00:01,000", "00:00:03,000", "剧集", "dialogue", "Patcha", "Parn",
                 "พัชชา", "样本对白不应被复制", "A", ""],
            ])
        self.book = dict(revision=8, entries=[person()])

    def plan(self, **kwargs):
        return stage.prepare(self.work, self.book, "Series", **kwargs)

    def test_known_alias_skips_lookup_and_separates_outputs(self):
        before = list(self.work.iterdir())
        jobs = self.plan(new_people=[(" phATCHa ", "00:01"), ("พัชชา", "00:02")])
        self.assertEqual(set(jobs), {"review", "picture"})
        self.assertEqual(before, list(self.work.iterdir()))
        digest = hashlib.sha256(self.draft.read_bytes()).hexdigest()
        for prompt in jobs.values():
            self.assertIn(digest, prompt)
            self.assertNotIn("样本对白不应被复制", prompt)
        self.assertIn("已核写法", jobs["review"])
        self.assertIn(stage.ISSUE_HEADER, jobs["review"])
        self.assertLess(jobs["review"].index("待Gemini终裁清单.tsv"), jobs["review"].index("Codex中文修订建议.tsv"))
        self.assertNotIn("待Gemini终裁清单.tsv", jobs["picture"])
        self.assertNotIn("花字精轴方案.tsv", jobs["review"])

    def test_missing_tag_with_evidence_and_real_conflict(self):
        old = person("General", "Parn")
        old["markdown"] = "Series 的角色"
        self.book["entries"] = [old]
        self.assertIn("GeneralParn", self.plan()["review"])
        candidates = dict(new_people=[("Parn", "00:01")])
        self.assertIn("facts", self.plan(**candidates))
        candidates["confirmed"] = [("Parn", "已核，见 GeneralParn")]
        self.assertNotIn("facts", self.plan(**candidates))
        jobs = self.plan(**candidates, questions=[("00:02", "Parn", "本集署名有异")])
        self.assertIn("本集署名有异", jobs["facts"])
        self.assertNotIn("本集署名有异", jobs["review"])

    def test_cross_series_ambiguous_and_incomplete_matches_do_not_suppress_lookup(self):
        for entries in ([person("Other")], [person(), person(name="Another")], [person(note="")]):
            self.book["entries"] = entries
            self.assertIn("facts", self.plan(new_people=[("Phatcha", "00:02")]))

    def test_unknown_person_grouped_across_timestamps_without_losing_new_questions(self):
        facts = self.plan(new_people=[("Name", "00:01"), ("name", "00:02"), ("Name", "00:01")],
                          questions=[("00:02", "Name", "剧中称谓有异")])["facts"]
        self.assertEqual(facts.count("核本剧身份和字幕用名"), 1)
        self.assertIn("00:01、00:02 Name", facts)
        self.assertIn("剧中称谓有异", facts)

    def test_cli_preview_then_two_independent_batches_leave_manual_work_intact(self):
        manual = self.work / "Codex中文修订建议.tsv"
        manual.write_bytes(b"existing")
        cmd = [sys.executable, "-X", "utf8", stage.__file__, str(self.episode), "--series", "Series",
               "--question", "00:01", "Name", "缺称谓"]
        preview = subprocess.check_output(cmd, encoding="utf-8")
        self.assertIn("--- facts.md ---", preview)
        self.assertFalse((self.work / "Codex派单").exists())
        batches = [Path(subprocess.check_output(cmd + ["--write"], encoding="utf-8").strip()) for _ in range(2)]
        self.assertNotEqual(*batches)
        for batch in batches:
            self.assertEqual(batch.parent, self.work.resolve() / "Codex派单")
            self.assertEqual({p.name for p in batch.iterdir()}, {"review.md", "picture.md", "facts.md"})
        self.assertEqual(manual.read_bytes(), b"existing")

    def test_wrong_or_header_only_draft_fails_before_dispatch(self):
        for header in ("错误", "\t".join(stage.review.DRAFT.split())):
            self.draft.write_text(header + "\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                self.plan()


if __name__ == "__main__":
    unittest.main()
