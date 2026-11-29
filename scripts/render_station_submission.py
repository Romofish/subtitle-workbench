"""Render the approved Subtitle Edit ASS and station logo from the original source."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from windows_environment import configure_tools

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app import media
from app.studio_export import canvas, events


def checksum(path):
    with path.open("rb") as src:
        digest = hashlib.sha256()
        for block in iter(lambda: src.read(1024 * 1024), b""):
            digest.update(block)
        return digest.hexdigest()


def publish_new(source, target):
    """Publish a new same-volume file without overwriting an existing edit."""
    if os.name == "nt":
        source.rename(target)
    else:
        os.link(source, target)


def render(source, ass, output, *, width=0, height=0, track=None, logo_top=None,
           center_crop=False, options=None, expected_source_sha256=None):
    """Publish a checked MP4 and posting options, retaining the exact burn inputs."""
    configure_tools()
    if not shutil.which("ffprobe") or not shutil.which("ffmpeg"):
        raise ValueError("请先安装 Studio 的 FFmpeg 工具，或在 WORKBENCH_TOOLS_DIR 指定安装路径。")
    source, ass, output = (Path(p).resolve() for p in (source, ass, output))
    if output.suffix.lower() != ".mp4":
        raise ValueError("成片文件须为 .mp4")
    posting = output.with_suffix(".投稿选项.md")
    if posting.exists() or output.exists():
        raise ValueError("此版已经存在，请选择新的成片名。")
    info = media.probe(source)
    if not info["duration_ms"]:
        raise ValueError("原片无法读取。")
    project = {"media": info}
    sw, sh = canvas(project, 0, 0)
    w, h = canvas(project, width, height)
    if w % 2 or h % 2:
        raise ValueError("H.264 成片画幅宽高须为偶数。")
    ass_size, cues = events(ass.read_bytes())
    if not cues or abs(ass_size[0] / ass_size[1] - w / h) > .015:
        raise ValueError("请选与目标画幅相符的定稿 ASS。")
    audio = [s for s in info["streams"] if s["codec_type"] == "audio"]
    if track is None and len(audio) == 1:
        track = audio[0]["index"]
    stream = next((s for s in audio if s["index"] == track), None)
    if not stream:
        raise ValueError("请用 --audio-track 选择泰语原声音轨的绝对流编号。")
    if logo_top is None:
        logo_top = round(h * .055)
    logo_width = max(2, 2 * round(w * .12 / 2))
    # The station PNG includes transparent padding around its lettering.
    if not 0 <= logo_top <= h - logo_width * 276 / 1704:
        raise ValueError("Logo 超出了成片画幅。")
    source_hash = checksum(source)
    if expected_source_sha256 and source_hash.lower() != expected_source_sha256.lower():
        raise ValueError("原片的 SHA-256 与项目记录不同。")
    episode = output.parent.parent if output.parent.name == "最终交付" else output.parent
    work = episode / "工作稿" / "成片压制"
    work.mkdir(parents=True, exist_ok=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    archive = work / output.stem
    if archive.exists():
        raise ValueError("工作稿中已有同名压制记录，请选择新版本名。")
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        stage = Path(tmp)
        evidence = stage / "inputs"
        evidence.mkdir()
        shutil.copyfile(ass, evidence / "final.ass")
        shutil.copyfile(ROOT / "assets/branding/tes-ai-cinema.png", evidence / "logo.png")
        size = f"scale={w}:{h}:flags=lanczos"
        if abs(sw/sh - w/h) > .015:
            if center_crop:
                size = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}"
            else:
                size = f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2"
        graph = (f"[0:v:0]{size},setsar=1,ass=final.ass[v];"
                 f"[1:v]format=rgba,crop=1704:276:512:632,scale={logo_width}:-2[logo];"
                 f"[v][logo]overlay=x={round(w*.005)}:y={logo_top}[out]")
        codec = ["-c:a", "copy"] if stream["codec_name"] in {"aac","opus","alac","mp3","ac3","eac3"} else ["-c:a","aac","-b:a","256k"]
        movie = stage / "submission.mp4"
        ff = ["ffmpeg","-v","error","-nostdin","-xerror"]
        subprocess.run(ff + ["-i",str(source),"-i","logo.png","-filter_complex",graph,"-map","[out]","-map",f"0:{track}",
                             "-c:v","libx264","-preset","medium","-crf","18","-pix_fmt","yuv420p",*codec,
                             "-map_chapters","-1","-movflags","+faststart",str(movie)], cwd=evidence, check=True)
        result = media.probe(movie)
        if not result["duration_ms"] or abs(result["duration_ms"]-info["duration_ms"]) > 100:
            raise ValueError("成片与原片时长相差超过 100ms。")
        subprocess.run(ff + ["-i",str(movie),"-map","0:v","-map","0:a","-f","null","-"],check=True)
        record = {"source":str(source),"source_sha256":source_hash,"ass_sha256":checksum(evidence/"final.ass"),
                  "logo_sha256":checksum(evidence/"logo.png"),"mp4_sha256":checksum(movie),"canvas":[w,h],
                  "duration_ms":result["duration_ms"],"audio_stream":track,"logo_top":logo_top,"filter":graph}
        (evidence/"manifest.json").write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding="utf-8")
        if options:
            shutil.copyfile(options, stage/"options.md")
        else:
            (stage/"options.md").write_text(f"# {output.stem}\n\n简介首句：字幕为大模型翻译，欢迎随时纠错。\n\n"
                "请核实原作者和原片链接；第三方节目加字幕时建议选转载。按本期人物、节目选分区和标签，按实际制作填写 AI 标识。\n",
                encoding="utf-8-sig")
        publish_new(movie, output)
        try:
            publish_new(stage/"options.md", posting)
            try:
                evidence.rename(archive)
            except OSError:
                posting.unlink()
                raise
        except OSError:
            output.unlink()
            raise
    return record


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("ass", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--width", type=int, default=0)
    parser.add_argument("--height", type=int, default=0)
    parser.add_argument("--audio-track", type=int, dest="track")
    parser.add_argument("--logo-top", type=int, help="Logo 上缘距画面顶边的像素数")
    parser.add_argument("--center-crop", action="store_true")
    parser.add_argument("--options", type=Path, help="本期已经写好的 B 站投稿选项")
    parser.add_argument("--expected-source-sha256")
    args = vars(parser.parse_args())
    print(json.dumps(render(**args),ensure_ascii=False,indent=2))
