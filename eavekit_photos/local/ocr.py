"""OCR：RapidOCR（PP-OCR 的 ONNX 版），纯 CPU。PDF 逐页渲染后识别，图片直接识别。"""

import time
from pathlib import Path
from typing import Any

KIND = "ocr"
IMAGE_EXTS = {"jpg", "jpeg", "png", "bmp", "webp", "gif"}
_engine = None


def available() -> str | None:
    try:
        import rapidocr  # noqa: F401
    except ImportError:
        return "没有安装 OCR 依赖：pip install 'eavekit-photos[local]'"  # i18n: 识别程序单独用，不带翻译
    return None


def _get_engine(threads: int):
    global _engine
    if _engine is None:
        from rapidocr import RapidOCR

        params = {}
        if threads > 0:
            params = {"EngineConfig.onnxruntime.intra_op_num_threads": threads}
        try:
            _engine = RapidOCR(params=params) if params else RapidOCR()
        except TypeError:  # 老版本没有 params 参数
            _engine = RapidOCR()
    return _engine


def _lines(engine, img) -> list[str]:
    out = engine(img)
    # rapidocr 3.x 返回对象（.txts）；更早的 rapidocr_onnxruntime 返回 (结果, 用时)
    if hasattr(out, "txts"):
        return [t for t in (out.txts or ()) if t and t.strip()]
    res = out[0] if isinstance(out, tuple) else out
    return [r[1] for r in (res or []) if len(r) > 1 and str(r[1]).strip()]


def run(path: Path, file: dict[str, Any], cfg) -> dict[str, Any]:
    t0 = time.perf_counter()
    engine = _get_engine(cfg.ocr.threads)
    ext = (file.get("ext") or "").lower()
    pages: list[str] = []
    if ext == "pdf":
        import pymupdf

        with pymupdf.open(path) as doc:
            for i, page in enumerate(doc):
                if i >= cfg.ocr.max_pages:
                    break
                png = page.get_pixmap(dpi=cfg.ocr.dpi).tobytes("png")
                pages.append("\n".join(_lines(engine, png)))
    elif ext in IMAGE_EXTS:
        from PIL import Image, ImageOps

        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((3000, 3000))  # 相机原图太大时缩一下，识别更快，字也够清楚
            import io

            buf = io.BytesIO()
            im.save(buf, "PNG")
        pages.append("\n".join(_lines(engine, buf.getvalue())))
    else:
        raise ValueError(f"不支持对 .{ext} 做 OCR")  # i18n: 识别程序单独用，不带翻译
    text = "\n\n".join(pages).strip()
    try:
        from importlib.metadata import version

        engine_name = f"rapidocr {version('rapidocr')}"
    except Exception:  # noqa: BLE001
        engine_name = "rapidocr"
    return {"text": text, "pages": pages, "engine": engine_name,
            "seconds": round(time.perf_counter() - t0, 2)}
