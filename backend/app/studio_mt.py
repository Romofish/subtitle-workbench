"""DashScope draft translation and historical model identifiers."""
from contextlib import closing, contextmanager
import base64
import ctypes
import json
import os
import re
import tempfile

from dotenv import dotenv_values
from fastapi import HTTPException
import httpx

from .store import connect, data_dir
from .studio_audio import ROOT

MODEL = {"local":"Hy-MT2-1.8B-Q4_K_M", "qwen":"qwen-mt-flash", "qwen_plus":"qwen-mt-plus", "qwen_lite":"qwen-mt-lite"}
DEFAULT_PROVIDER = "qwen_plus"
PRESETS = {
    "qwen_plus": ("Qwen-MT Plus", "泰中字幕初译，优先质量"),
    "qwen": ("Qwen-MT Flash", "快速初译，降低批量调用成本"),
    "qwen_lite": ("Qwen-MT Lite", "简单句快速预览，支持泰文和简体中文"),
}
REGIONS = {"beijing":("cn-beijing", "dashscope.aliyuncs.com"),
           "singapore":("ap-southeast-1", "dashscope-intl.aliyuncs.com")}


MODEL_PATTERN = r"^qwen-mt-[a-z0-9][a-z0-9.-]{0,95}$"


def model_id(provider):
    if provider in MODEL:
        return MODEL[provider]
    if isinstance(provider, str) and re.fullmatch(MODEL_PATTERN, provider):
        return provider
    return None


def catalogue():
    choices = {provider: label for provider, (label, _) in PRESETS.items()}
    with closing(connect()) as conn:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='studio_adopted_mt' AND type='table'").fetchone():
            for row in conn.execute("SELECT model FROM studio_adopted_mt ORDER BY model"):
                if row[0] not in MODEL.values():
                    choices[row[0]] = row[0]
    return choices


def enabled(provider):
    return provider in PRESETS or bool(model_id(provider) and provider in catalogue())


def provider_for_model(value):
    for provider, model in MODEL.items():
        if model == value and provider in PRESETS:
            return provider
    if value not in MODEL and enabled(value):
        return value
    raise HTTPException(422, "请选择列表中的千问翻译模型。")


class Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def dpapi(raw, protect):
    if os.name != "nt":
        raise HTTPException(422, "请在服务环境中设置 DASHSCOPE_API_KEY")
    buf = ctypes.create_string_buffer(raw)
    source, out = Blob(len(raw), ctypes.cast(buf, ctypes.c_void_p)), Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    method = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    if not method(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(out)):
        raise HTTPException(422, "无法使用当前 Windows 账号读取或保存密钥，请重新配置。")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(out.data))


def credentials():
    file = data_dir() / ".studio-qwen.json"
    saved = json.loads(file.read_text(encoding="utf-8")) if file.is_file() else {}
    env_key = os.getenv("DASHSCOPE_API_KEY") or dotenv_values(ROOT / ".env").get("DASHSCOPE_API_KEY")
    return saved, env_key


def store_credentials(region, workspace, key, model=None):
    saved, env_key = credentials()
    if key:
        saved["secret"] = base64.b64encode(dpapi(key.encode(), True)).decode()
    elif not (saved.get("secret") or env_key):
        raise HTTPException(422, "请输入阿里云百炼 API Key")
    saved.update(region=region if region is not None else saved.get("region", "beijing"),
                 workspace=workspace if workspace is not None else saved.get("workspace", ""))
    if model is not None:
        saved["provider"] = provider_for_model(model)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=data_dir(), delete=False) as temp:
        json.dump(saved, temp)
    os.replace(temp.name, data_dir() / ".studio-qwen.json")


def status():
    saved, env_key = credentials()
    available = bool(saved.get("secret") or env_key)
    provider = saved.get("provider") or DEFAULT_PROVIDER
    return dict(local=False, qwen=available, qwen_plus=available,
                configured=available, can_store_key=os.name == "nt", provider=provider,
                model=model_id(provider) or MODEL[DEFAULT_PROVIDER],
                region=saved.get("region","beijing"), workspace=saved.get("workspace",""))


def settings():
    return status() | {"models": [
        {"id": model_id(provider), "label": label, "description": PRESETS.get(provider, ("", "已采用的模型"))[1],
         "recommended": provider == DEFAULT_PROVIDER}
        for provider, label in catalogue().items()
    ]}


class IncompleteTranslation(RuntimeError):
    """The returned translation is incomplete."""


class TranslationLimit(IncompleteTranslation):
    """The batch exceeded an input or output limit."""


def content(response):
    if response.status_code in (401,403):
        raise RuntimeError("千问凭证或地域不匹配，请检查 API Key、地域和工作空间。")
    if response.status_code in (400, 413, 429):
        try:
            error = response.json().get("error") or {}
        except ValueError:
            error = {}
        code = error.get("code")
        message = str(error.get("message", "")).lower()
        if response.status_code == 413 or (response.status_code == 400 and (
                code == "context_length_exceeded" or "range of input length" in message
                or "maximum context length" in message or "input tokens exceed" in message)):
            raise TranslationLimit("泰文和上下文超过模型的输入上限。")
        if response.status_code == 429:
            if code in ("AllocationQuota.FreeTierOnly", "AllocationQuota.NoFreeQuota", "Arrearage"):
                raise RuntimeError("百炼返回额度或计费限制，请核对当前工作空间的用量与计费状态。")
            raise RuntimeError("百炼暂时限制请求频率、Token 用量或额度，已完成的初译已保留。")
    if not response.is_success:
        raise RuntimeError(f"翻译服务返回 HTTP {response.status_code}，已完成的初译已保留。")
    choice = response.json()["choices"][0]
    text = choice["message"]["content"]
    if choice.get("finish_reason") == "length":
        raise TranslationLimit("初译回稿超过模型的输出上限。")
    if not isinstance(text, str) or not text.strip():
        raise IncompleteTranslation("模型未返回完整译文，可以重新生成缺少的句子。")
    return text.strip()


def api_credentials():
    saved, env_key = credentials()
    key = dpapi(base64.b64decode(saved["secret"]),False).decode() if saved.get("secret") else env_key
    if not key:
        raise RuntimeError("请先配置千问 API Key")
    region, legacy = REGIONS[saved.get("region","beijing")]
    ws = saved.get("workspace","")
    host = f"{ws}.{region}.maas.aliyuncs.com" if ws else legacy
    return f"https://{host}/compatible-mode/v1", key


@contextmanager
def translator(provider):
    if not enabled(provider):
        raise RuntimeError("请选择可用的初译模型，旧混元译稿可在项目内查阅。")
    base, key = api_credentials()
    address = base + "/chat/completions"
    with httpx.Client(timeout=httpx.Timeout(240, connect=20), headers={"Authorization": "Bearer "+key}) as client:
        def translate(text, context=None):
            options = {"source_lang":"th","target_lang":"zh"}
            if context:
                options.update(translation_options(context))
            return content(client.post(address,json={"model":model_id(provider),
                "messages":[{"role":"user","content":text}],
                "translation_options":options}))
        yield translate


def translation_options(context):
    """Keep the target turn separate from background in DashScope's single-message MT API."""
    result = {}
    if context["terms"]:
        result["terms"] = [{"source":item["source"], "target":item["target"]} for item in context["terms"]]
    if context["examples"]:
        result["tm_list"] = context["examples"]
    if context.get("batch_guide"):
        return result | {"domains": context["batch_guide"]}
    hints = {k:context[k] for k in ("speaker", "addressee", "before", "before_speaker", "before_addressee",
                                    "after", "after_speaker", "after_addressee", "background")
             if context.get(k)}
    term_notes = [{key:entry[key] for key in ("source","note")} for entry in context["terms"] if entry.get("note")]
    if term_notes:
        hints["term_notes"] = term_notes
    if hints:
        result["domains"] = ("Conversational Thai subtitles in Simplified Chinese. "
                             "Translate only the input turn. These are read-only contextual cues. "
                             "Do not add biographical details or infer relationships. "
                             + json.dumps(hints, ensure_ascii=False))
    return result
