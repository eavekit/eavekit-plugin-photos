"""场景标签：Chinese-CLIP（OFA-Sys/chinese-clip-vit-base-patch16），图片和一组中文标签算相似度，取最像的几个。

标签表由后台下发（后台「图集」设置里改），节点按标签表算一遍文字特征缓存起来。
模型第一次用时从 Hugging Face 下载（约 750 MB）；国内网络默认走 hf-mirror.com 镜像，可在 [scene] 里改。
依赖 torch + transformers，比较重，建议放在有显卡的那台电脑上：pip install 'eavekit-photos[local]'
"""

import os
import threading
import time
from pathlib import Path
from typing import Any

KIND = "scene"
IMAGE_EXTS = {"jpg", "jpeg", "png", "bmp", "webp", "gif", "tif", "tiff"}
DEFAULT_MODEL = "OFA-Sys/chinese-clip-vit-base-patch16"
# 后台没下发标签表时用这一组
DEFAULT_LABELS = ["合影", "颁奖", "比赛现场", "答辩", "会议", "讲座", "实验室", "做实验", "野外采样", "河道", "湖泊",  # i18n: 识别程序单独用，不带翻译
                  "水面", "无人船", "无人机", "电路板", "电脑屏幕", "海报", "证书", "文档", "展台", "户外", "室内", "夜景"]  # i18n: 识别程序单独用，不带翻译
PROMPT = "一张{}的照片"  # i18n: 识别程序单独用，不带翻译

_state: dict[str, Any] = {}
_loading = threading.Lock()  # 任务线程和查询线程可能同时来装模型


def _unit(out: Any):
    """特征归一化。transformers 5 起返回一个对象，之前直接是张量。"""
    v = getattr(out, "pooler_output", out)
    return v / v.norm(dim=-1, keepdim=True)


def available() -> str | None:
    try:
        import torch  # noqa: F401
        import transformers  # noqa: F401
    except ModuleNotFoundError as e:
        if e.name in ("torch", "transformers"):
            return "没有安装场景标签依赖：pip install 'eavekit-photos[local]'"  # i18n: 识别程序单独用，不带翻译
        return f"场景标签依赖装了但导入失败：{e}"[:300]  # i18n: 识别程序单独用，不带翻译
    except (ImportError, OSError) as e:  # Windows 缺 VC 运行库时 torch 抛的是 OSError
        return f"场景标签依赖装了但导入失败：{e}"[:300]  # i18n: 识别程序单独用，不带翻译
    return None


def _scene_cfg(cfg):
    return getattr(cfg, "scene", None)


def _load(cfg):
    with _loading:
        return _load_once(cfg)


def _load_once(cfg):
    if "model" in _state:
        return _state["model"], _state["proc"], _state["device"]
    sc = _scene_cfg(cfg)
    endpoint = getattr(sc, "hf_endpoint", "") if sc else ""
    if endpoint and "HF_ENDPOINT" not in os.environ:
        os.environ["HF_ENDPOINT"] = endpoint
    import torch
    from transformers import ChineseCLIPModel, ChineseCLIPProcessor

    name = (getattr(sc, "model", "") if sc else "") or DEFAULT_MODEL
    cache = str(cfg.work_dir / "models" / "hf")
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = ChineseCLIPModel.from_pretrained(name, cache_dir=cache).to(device).eval()
    proc = ChineseCLIPProcessor.from_pretrained(name, cache_dir=cache)
    _state.update(model=model, proc=proc, device=device)
    return model, proc, device


def _text_features(cfg, labels: list[str]):
    key = tuple(labels)
    if _state.get("labels") == key:
        return _state["text"]
    import torch

    model, proc, device = _load(cfg)
    with torch.no_grad():
        inputs = proc(text=[PROMPT.format(x) for x in labels], padding=True, return_tensors="pt").to(device)
        t = _unit(model.get_text_features(**inputs))
    _state.update(labels=key, text=t)
    return t


def rank(image_vec, text_vecs, labels: list[str], top: int = 5, min_prob: float = 0.08) -> list[dict[str, Any]]:
    """图片特征和各标签特征的相似度 → softmax 概率，取前几个、概率够高的。"""
    logits = 100.0 * image_vec @ text_vecs.T
    probs = logits.softmax(dim=-1)[0].tolist()
    order = sorted(range(len(labels)), key=lambda i: -probs[i])[:top]
    if not order:
        return []
    picked = [i for i in order if probs[i] >= min_prob] or order[:1]  # 至少给一个最像的
    return [{"label": labels[i], "score": round(probs[i], 3)} for i in picked]


def run(path: Path, file: dict[str, Any], cfg) -> dict[str, Any]:
    t0 = time.perf_counter()
    ext = (file.get("ext") or "").lower()
    if ext not in IMAGE_EXTS:
        raise ValueError(f"不支持对 .{ext} 打场景标签")  # i18n: 识别程序单独用，不带翻译
    import torch
    from PIL import Image, ImageOps

    labels = [str(x) for x in ((file.get("params") or {}).get("labels") or DEFAULT_LABELS)][:200]
    model, proc, device = _load(cfg)
    text = _text_features(cfg, labels)
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((1024, 1024))
    with torch.no_grad():
        inputs = proc(images=im, return_tensors="pt").to(device)
        v = _unit(model.get_image_features(**inputs))
    tags = rank(v, text, labels)
    return {"tags": tags, "model": (getattr(_scene_cfg(cfg), "model", "") or DEFAULT_MODEL),
            "seconds": round(time.perf_counter() - t0, 2)}
