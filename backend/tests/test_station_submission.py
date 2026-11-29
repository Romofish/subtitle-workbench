from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from app.studio_export import station_header

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from render_station_submission import checksum, render


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg required")
def test_final_uses_confirmed_track_and_keeps_the_burned_ass(tmp_path):
    movie = tmp_path / "source.mp4"
    subprocess.run(["ffmpeg","-v","error","-f","lavfi","-i","color=s=320x180:r=10",
                    "-f","lavfi","-i","anullsrc=r=48000","-map","0:v","-map","1:a","-map","1:a",
                    "-t","1","-c:v","libx264","-c:a","aac",str(movie)],check=True)
    ass = tmp_path / "approved.ass"
    ass.write_text(station_header(320,180,True) +
                   "\nDialogue: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,人工定稿\n",encoding="utf-8-sig")
    out = tmp_path/"最终交付"/"成片.mp4"
    with pytest.raises(ValueError, match="audio-track"):
        render(movie,ass,out)
    with pytest.raises(ValueError, match="SHA-256"):
        render(movie,ass,out,track=2,expected_source_sha256="0"*64)
    record = render(movie,ass,out,track=2,expected_source_sha256=checksum(movie))
    assert record["audio_stream"]==2 and record["canvas"]==[320,180] and record["mp4_sha256"]==checksum(out)
    assert (tmp_path/"工作稿"/"成片压制"/"成片"/"final.ass").read_bytes()==ass.read_bytes()
    assert set(p.name for p in out.parent.iterdir())=={"成片.mp4","成片.投稿选项.md"}
    with pytest.raises(ValueError, match="已经存在"):
        render(movie,ass,out,track=2)
