import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import wave


ROOT = Path(__file__).resolve().parents[1]


def word(start, end, text, punctuation=""):
    return dict(begin_time=start, end_time=end, text=text, punctuation=punctuation)


@unittest.skipUnless(importlib.util.find_spec("numpy"), "Studio speech requires NumPy")
class StudioCloudAlignmentTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.wav = self.folder / "track.wav"
        self.rttm = self.folder / "turns.rttm"
        self.provider_result = self.folder / "provider.json"
        with wave.open(str(self.wav), "wb") as stream:
            stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            stream.writeframes(bytes(5 * 16000 * 2))

    def run_alignment(self, payload, *, manual=False, check=True):
        self.provider_result.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        command = [sys.executable, "-X", "utf8", str(ROOT / "scripts/studio_speech.py"), "cloud", str(self.wav),
                   str(self.rttm), str(self.provider_result), str(self.folder)]
        if manual:
            command.append("--manual")
        result = subprocess.run(command, capture_output=True, encoding="utf-8")
        if check:
            self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def evidence(self):
        return json.loads((self.folder / "transcription.json").read_text(encoding="utf-8"))

    def test_manual_keeps_sentence_text_and_cloud_time_without_rttm(self):
        sentences = [dict(begin_time=1470, end_time=2870, text="สวัสดีค่ะ  ไปไหนเหรอ?", words=[])]
        self.run_alignment({"transcripts": [{"sentences": sentences}]}, manual=True)
        actual = self.evidence()
        self.assertEqual(actual["result"]["language"], "th")
        self.assertEqual(actual["result"]["sentences"], sentences)
        self.assertEqual(actual["windows"], [dict(start=1470, end=2870, candidates=[], stem=None,
                                                  text="สวัสดีค่ะ  ไปไหนเหรอ?", flags=[])])

    def test_diarization_keeps_punctuation_unmatched_speech_and_blank_stem_review(self):
        self.rttm.write_text("SPEAKER file 1 0.100 1.000 <NA> <NA> speaker_a <NA> <NA>\n"
                             "SPEAKER file 1 1.100 1.000 <NA> <NA> speaker_b <NA> <NA>\n"
                             "SPEAKER file 1 2.200 0.500 <NA> <NA> speaker_a <NA> <NA>\n"
                             "SPEAKER file 1 2.200 0.500 <NA> <NA> speaker_b <NA> <NA>\n", encoding="ascii")
        voices = self.folder / "voices" / "2200-2700"
        voices.mkdir(parents=True)
        (voices / "A.wav").touch()
        (voices / "B.wav").touch()
        sentences = [
            dict(begin_time=100, end_time=1400, text="ไป  แล้วเหรอ? เออ!",
                 words=[word(100, 600, "ไป"), word(600, 1000, "แล้วเหรอ", "?"), word(1200, 1400, "เออ", "!")]),
            dict(begin_time=3100, end_time=3600, text="ขอบคุณนะ!", words=[word(3200, 3450, "ขอบคุณ")]),
        ]
        self.run_alignment({"transcripts": [{"sentences": sentences}]})
        actual = self.evidence()
        self.assertEqual(actual["result"]["sentences"], sentences)
        self.assertEqual([item["text"] for item in actual["windows"]], ["ไป  แล้วเหรอ?", "เออ!", "", "ขอบคุณนะ!"])
        self.assertEqual([item["candidates"] for item in actual["windows"]],
                         [["speaker_a"], ["speaker_b"], ["speaker_a", "speaker_b"], []])
        self.assertEqual((actual["windows"][3]["start"], actual["windows"][3]["end"]), (3100, 3600))
        self.assertIn("unmatched_speech", actual["windows"][3]["flags"])
        self.assertTrue(actual["windows"][2]["has_stems"])
        self.assertIsNone(actual["windows"][2]["stem"])

    def test_silence_and_invalid_results_are_distinct(self):
        self.run_alignment({"transcripts": [{"text": "", "sentences": []}]}, manual=True)
        self.assertEqual(self.evidence()["windows"], [])
        result = self.run_alignment({"transcripts": [{"text": "สวัสดี", "sentences": []}]}, manual=True, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("缺少字幕时码", result.stderr)


if __name__ == "__main__":
    unittest.main()
