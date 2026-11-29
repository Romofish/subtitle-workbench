"""Run a fresh, tool-free Codex session with an explicit material projection."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from fastapi import HTTPException


def run_json(prompt, material, schema, images=()):
    executable = shutil.which("codex.exe" if os.name == "nt" else "codex")
    if not executable:
        raise HTTPException(503, "找不到 Codex CLI，可用同一份材料在当前聊天中制作。")
    with tempfile.TemporaryDirectory(prefix="studio-review-cli-") as temp:
        folder = Path(temp)
        spec, output = folder / "schema.json", folder / "result.json"
        spec.write_text(json.dumps(schema), encoding="utf-8")
        args = [executable, "exec", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config",
                "--sandbox", "read-only", "-c", 'approval_policy="never"', "-c", 'web_search="disabled"',
                "--disable", "apps", "--disable", "plugins", "--disable", "shell_tool", "--disable", "unified_exec",
                "--cd", temp, "--output-schema", str(spec), "-o", str(output)]
        for path in images:
            args.extend(["--image", str(path)])
        args.append("-")
        try:
            subprocess.run(args, input=(prompt+"\n"+json.dumps(material, ensure_ascii=False)).encode(),
                           cwd=temp, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=600,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            result = json.loads(output.read_text(encoding="utf-8-sig"))
        except subprocess.TimeoutExpired as exc:
            raise HTTPException(504, "本批 Codex 超时，已保存的区间可继续使用。") from exc
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            raise HTTPException(503, "Codex 未返回有效结果，请核对本机 CLI 登录与网络后续跑。") from exc
        if not isinstance(result, dict):
            raise HTTPException(422, "Codex 返回格式不符。")
        return result
