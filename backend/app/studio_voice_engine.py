"""Read-only cross-recording speaker comparison. No assignment or enrollment."""

from collections import defaultdict
import json
import math
import subprocess

from fastapi import HTTPException

from . import studio_audio, studio_voices

# Provisional cosine gates for review only. Keep these independent of autofill.
MODELS = ("ERes2Net", "TitaNet-small")
MIN_SCORES = (0.50, 0.60)
MIN_MARGIN = 0.10
NEED_REFERENCES = "未确认：需要至少两位不同发声者的有效跨片样本。"


def _abstain(reason, scores=None):
    return dict(candidate=None, reason=reason, sample_id=None, scores=scores or [])


def _encode_batch(media, spans, references):
    models = (studio_audio.EMBEDDING, studio_audio.SHERPA / "nemo_en_titanet_small.onnx")
    if not studio_audio.PYTHON.is_file():
        raise HTTPException(503, "缺少 Studio 本机语音环境，无法进行双模型声音复核。")
    for name, model in zip(MODELS, models, strict=True):
        if not model.is_file():
            raise HTTPException(503, f"缺少本机 {name} 声纹模型，请安装 {model.name}。")
    track = studio_voices.aligned_pcm(media)
    header = dict(lengths=[len(row["pcm"]) for row in references], spans=spans)
    command = [str(studio_audio.PYTHON), "-X", "utf8",
               str(studio_audio.ROOT / "scripts/studio_voice_embedding.py"), "--dual",
               str(track), *map(str, models)]
    payload = json.dumps(header).encode() + b"\n" + b"".join(row["pcm"] for row in references)
    process = subprocess.run(command, input=payload, check=True, capture_output=True,
                             timeout=max(120, 2 * (len(references) + len(spans))))
    enrolled, queries = json.loads(process.stdout)
    if len(enrolled) != len(references) or len(queries) != len(spans):
        raise ValueError("Missing voice embeddings")
    return enrolled, queries


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def _unit(values):
    length = math.hypot(*values)
    if not length or not math.isfinite(length):
        raise ValueError("Invalid voice embedding")
    return [x / length for x in values]


def _profiles(references, enrolled):
    # Only use the same usable reference set in both models.
    groups = defaultdict(list)
    for row, pair in zip(references, enrolled, strict=True):
        if pair is not None:
            groups[row["performer"].strip().casefold()].append((row, pair))

    profiles = {}
    for members in groups.values():
        centers = []
        for model_vectors in zip(*(pair for _, pair in members), strict=True):
            centers.append(_unit([sum(column) for column in zip(*model_vectors, strict=True)]))
        profiles[members[0][0]["performer"].strip()] = centers, members
    return profiles


def _decide(pair, profiles):
    if pair is None:
        return _abstain("未确认：未取得完整、可用的双模型声音特征。")
    scores = []
    passed = True
    for index, (model, query, threshold) in enumerate(zip(MODELS, pair, MIN_SCORES, strict=True)):
        ranking = sorted(((_dot(query, centers[index]), name)
                          for name, (centers, _) in profiles.items()), reverse=True)
        score, name = ranking[0]
        margin = score - ranking[1][0]
        if not math.isfinite(score) or not math.isfinite(margin):
            raise ValueError("Invalid voice score")
        scores.append(dict(model=model, name=name, score=round(score, 4), margin=round(margin, 4)))
        passed &= score >= threshold and margin >= MIN_MARGIN
    name = scores[0]["name"]
    if name != scores[1]["name"]:
        return _abstain("未确认：两个模型指向不同的人，请回听原声。", scores)
    if not passed:
        return _abstain("未确认：有模型的相似度或领先差值不足，可能是其他人。", scores)

    def similarity(member):
        return sum(_dot(q, ref) for q, ref in zip(pair, member[1], strict=True))

    closest, _ = max(profiles[name][1], key=similarity)
    return dict(candidate=name, reason="两个模型的候选一致，请回听确认。",
                sample_id=closest["id"], scores=scores)


def compare(media, spans, references):
    """Return one suggestion or abstention per input span, in the original order."""
    if not spans:
        return []
    usable = []
    for row in references:
        name = row["performer"].strip().casefold()
        if (name in studio_voices.GENERIC or name in studio_voices.UNKNOWN_SPEAKERS
                or studio_voices.CLUSTER_LABEL.fullmatch(name)
                or (row.get("media_sha") and row["media_sha"] == media.get("sha256"))
                or not row["pcm"]):
            continue
        usable.append(row)
    if len({row["performer"].strip().casefold() for row in usable}) < 2:
        return [_abstain(NEED_REFERENCES) for _ in spans]
    results = [_abstain("未确认：需要 2 至 30 秒的单人原声。") for _ in spans]
    indices = [i for i, (start, end) in enumerate(spans) if start >= 0 and 2000 <= end-start <= 30000]
    if not indices:
        return results
    try:
        enrolled, queries = _encode_batch(media, [spans[i] for i in indices], usable)
        profiles = _profiles(usable, enrolled)
        if len(profiles) < 2:
            return [_abstain(NEED_REFERENCES) for _ in spans]
        for i, pair in zip(indices, queries, strict=True):
            results[i] = _decide(pair, profiles)
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, IndexError) as exc:
        raise HTTPException(503, "本机双模型声音复核失败，请检查语音环境、模型和原片音轨。") from exc
    return results
