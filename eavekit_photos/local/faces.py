"""人脸：检测（SCRFD）+ 对齐 + 特征（ArcFace），模型是 InsightFace 的 buffalo_l，用 onnxruntime 直接跑。

不依赖 insightface 这个 pip 包（它在 Windows 上要编译），检测框解码和对齐照它的做法自己写在这里。
注意：buffalo_l 模型的许可只允许非商业用途；结果只在后台可见。

返回给后台：每张脸的框、5 个关键点、检测分数、512 维特征（float32，base64）和一张 160 像素的头像小图。
分组（谁和谁是同一个人）在后台做，节点只管算特征。
"""

import base64
import io
import logging
import time
import zipfile
from pathlib import Path
from typing import Any

KIND = "faces"
IMAGE_EXTS = {"jpg", "jpeg", "png", "bmp", "webp", "gif", "tif", "tiff"}
MODEL_URL = "https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip"
MODEL_SIZE = 288621354
MODEL_SHA256 = "80ffe37d8a5940d59a7384c201a2a38d4741f2f3c51eef46ebb28218a7b0ca2f"
DET_FILE, REC_FILE = "det_10g.onnx", "w600k_r50.onnx"
DET_SIZE = 640
# ArcFace 对齐用的 5 个标准点（112×112）：左眼、右眼、鼻尖、左嘴角、右嘴角
ARC_DST = [(38.2946, 51.6963), (73.5318, 51.5014), (56.0252, 71.7366), (41.5493, 92.3655), (70.7299, 92.2041)]

log = logging.getLogger("eavekit.photos")
_models: dict[str, Any] = {}


def available() -> str | None:
    try:
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401
    except ImportError:
        return "没有安装人脸依赖：pip install 'eavekit-photos[local]'"  # i18n: 识别程序单独用，不带翻译
    return None


# ---------------- 模型 ----------------

def model_dir(cfg) -> Path:
    d = getattr(cfg, "faces", None)
    if d is not None and d.model_dir:
        return Path(d.model_dir)
    return cfg.work_dir / "models" / "buffalo_l"


def ensure_models(cfg) -> Path:
    """第一次用时从 InsightFace 的 GitHub 发布页下载 buffalo_l（约 280 MB，只解出要用的两个文件）。

    GitHub 在国内常下到一半被断开：fetch.download 会断点续传，没下完就抛错让任务等自动重试，
    已下的部分留在 buffalo_l.zip.part，下次接着下。默认地址的包核对大小和 sha256。
    """
    d = model_dir(cfg)
    if (d / DET_FILE).is_file() and (d / REC_FILE).is_file():
        return d
    from ..fetch import download

    d.mkdir(parents=True, exist_ok=True)
    url = getattr(getattr(cfg, "faces", None), "model_url", "") or MODEL_URL
    official = url == MODEL_URL
    pkg = d / "buffalo_l.zip"
    if not pkg.is_file():
        log.info("faces: fetching model %s -> %s", url, d)
        download(url, pkg, size=MODEL_SIZE if official else None, sha256=MODEL_SHA256 if official else "")
    try:
        with zipfile.ZipFile(pkg) as z:
            for name in z.namelist():
                base = name.rsplit("/", 1)[-1]
                if base in (DET_FILE, REC_FILE):
                    tmp = d / (base + ".tmp")
                    tmp.write_bytes(z.read(name))
                    tmp.replace(d / base)
    except zipfile.BadZipFile:
        pkg.unlink(missing_ok=True)
        raise RuntimeError("人脸模型包损坏，已删除，下次重试会重新下载") from None  # i18n: 识别程序单独用，不带翻译
    if not (d / DET_FILE).is_file() or not (d / REC_FILE).is_file():
        pkg.unlink(missing_ok=True)
        raise RuntimeError(f"模型包里没有 {DET_FILE} / {REC_FILE}")  # i18n: 识别程序单独用，不带翻译
    pkg.unlink(missing_ok=True)
    return d


def _session(path: Path, threads: int):
    import onnxruntime as ort

    opts = ort.SessionOptions()
    if threads > 0:
        opts.intra_op_num_threads = threads
    avail = ort.get_available_providers()
    providers = [p for p in ("CUDAExecutionProvider", "DmlExecutionProvider", "CPUExecutionProvider") if p in avail]
    return ort.InferenceSession(str(path), sess_options=opts, providers=providers)


def _get(cfg):
    if "det" not in _models:
        d = ensure_models(cfg)
        threads = getattr(getattr(cfg, "faces", None), "threads", 0)
        _models["det"] = _session(d / DET_FILE, threads)
        _models["rec"] = _session(d / REC_FILE, threads)
    return _models["det"], _models["rec"]


# ---------------- 检测（SCRFD） ----------------

def _nms(dets, thresh: float = 0.4):
    import numpy as np

    x1, y1, x2, y2, scores = dets[:, 0], dets[:, 1], dets[:, 2], dets[:, 3], dets[:, 4]
    areas = (x2 - x1 + 1) * (y2 - y1 + 1)
    order = scores.argsort()[::-1]
    keep = []
    while order.size > 0:
        i = order[0]
        keep.append(i)
        xx1 = np.maximum(x1[i], x1[order[1:]])
        yy1 = np.maximum(y1[i], y1[order[1:]])
        xx2 = np.minimum(x2[i], x2[order[1:]])
        yy2 = np.minimum(y2[i], y2[order[1:]])
        inter = np.maximum(0.0, xx2 - xx1 + 1) * np.maximum(0.0, yy2 - yy1 + 1)
        ovr = inter / (areas[i] + areas[order[1:]] - inter)
        order = order[np.where(ovr <= thresh)[0] + 1]
    return keep


def detect(det, img, threshold: float = 0.5):
    """img：RGB 的 PIL 图。返回 [(x1, y1, x2, y2, score), ...] 和对应的 5 个关键点，坐标是原图像素。"""
    import numpy as np
    from PIL import Image

    w, h = img.size
    scale = DET_SIZE / max(w, h)
    nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
    canvas = Image.new("RGB", (DET_SIZE, DET_SIZE))
    canvas.paste(img.resize((nw, nh), Image.BILINEAR), (0, 0))
    blob = (np.asarray(canvas, dtype=np.float32) - 127.5) / 128.0
    blob = blob.transpose(2, 0, 1)[None]
    outs = det.run(None, {det.get_inputs()[0].name: blob})
    fmc, strides, anchors = 3, (8, 16, 32), 2
    scores_l, boxes_l, kps_l = [], [], []
    for i, stride in enumerate(strides):
        scores = outs[i].reshape(-1)
        bbox = outs[i + fmc].reshape(-1, 4) * stride
        kps = outs[i + fmc * 2].reshape(-1, 10) * stride
        fh, fw = DET_SIZE // stride, DET_SIZE // stride
        centers = np.stack(np.mgrid[:fh, :fw][::-1], axis=-1).astype(np.float32).reshape(-1, 2) * stride
        centers = np.repeat(centers, anchors, axis=0)
        pos = np.where(scores >= threshold)[0]
        if pos.size == 0:
            continue
        c = centers[pos]
        b = bbox[pos]
        boxes_l.append(np.stack([c[:, 0] - b[:, 0], c[:, 1] - b[:, 1], c[:, 0] + b[:, 2], c[:, 1] + b[:, 3]], axis=-1))
        k = kps[pos].reshape(-1, 5, 2) + c[:, None, :]
        kps_l.append(k)
        scores_l.append(scores[pos])
    if not scores_l:
        return [], []
    scores = np.concatenate(scores_l)
    boxes = np.concatenate(boxes_l) / scale
    kps = np.concatenate(kps_l) / scale
    dets = np.hstack([boxes, scores[:, None]]).astype(np.float32)
    keep = _nms(dets)
    dets, kps = dets[keep], kps[keep]
    dets[:, [0, 2]] = dets[:, [0, 2]].clip(0, w)
    dets[:, [1, 3]] = dets[:, [1, 3]].clip(0, h)
    return dets, kps


# ---------------- 对齐与特征（ArcFace） ----------------

def _similarity(src, dst):
    """最小二乘相似变换（Umeyama），返回 2×3 矩阵，把 src 点映射到 dst。"""
    import numpy as np

    src, dst = np.asarray(src, dtype=np.float64), np.asarray(dst, dtype=np.float64)
    ms, md = src.mean(0), dst.mean(0)
    s0, d0 = src - ms, dst - md
    cov = d0.T @ s0 / len(src)
    u, sv, vt = np.linalg.svd(cov)
    d = np.ones(2)
    if np.linalg.det(cov) < 0:
        d[1] = -1
    r = u @ np.diag(d) @ vt
    var = (s0 ** 2).sum() / len(src)
    scale = (sv * d).sum() / var
    t = md - scale * r @ ms
    return np.hstack([scale * r, t[:, None]])


def align(img, kps):
    """按 5 个关键点把脸摆正成 112×112。"""
    import numpy as np
    from PIL import Image

    m = _similarity(kps, ARC_DST)
    full = np.vstack([m, [0, 0, 1]])
    inv = np.linalg.inv(full)[:2]  # PIL 要的是输出 → 输入的变换
    return img.transform((112, 112), Image.AFFINE, data=tuple(inv.reshape(-1)), resample=Image.BILINEAR)


def embed(rec, face112):
    import numpy as np

    blob = (np.asarray(face112, dtype=np.float32) - 127.5) / 127.5
    blob = blob.transpose(2, 0, 1)[None]
    v = rec.run(None, {rec.get_inputs()[0].name: blob})[0][0].astype(np.float32)
    return v / (np.linalg.norm(v) + 1e-9)


def _crop(img, box, side: int = 160) -> str:
    """头像小图：以脸为中心放大 1.6 倍的正方形，JPEG base64。"""
    x1, y1, x2, y2 = box[:4]
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    half = max(x2 - x1, y2 - y1) * 0.8
    im = img.crop((int(cx - half), int(cy - half), int(cx + half), int(cy + half))).resize((side, side))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode()


def load_image(path: Path):
    from PIL import Image, ImageOps

    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
    im.thumbnail((2400, 2400))  # 相机原图太大时缩一下；合影里的小脸也还够
    return im


def analyze(img, det, rec, min_size: int = 28, min_score: float = 0.6) -> list[dict[str, Any]]:
    w, h = img.size
    dets, kps = detect(det, img)
    faces = []
    for box, kp in zip(dets, kps, strict=False):
        x1, y1, x2, y2, score = (float(v) for v in box)
        if score < min_score or min(x2 - x1, y2 - y1) < min_size:
            continue
        vec = embed(rec, align(img, kp))
        faces.append({
            # 框和关键点存成相对原图的比例（0–1），后台画框时不用管缩放
            "box": [round(x1 / w, 4), round(y1 / h, 4), round(x2 / w, 4), round(y2 / h, 4)],
            "kps": [[round(float(x) / w, 4), round(float(y) / h, 4)] for x, y in kp],
            "score": round(score, 3),
            "size": int(min(x2 - x1, y2 - y1)),
            "embedding": base64.b64encode(vec.astype("<f4").tobytes()).decode(),
            "thumb": _crop(img, (x1, y1, x2, y2)),
        })
    return faces


def run(path: Path, file: dict[str, Any], cfg) -> dict[str, Any]:
    t0 = time.perf_counter()
    ext = (file.get("ext") or "").lower()
    if ext not in IMAGE_EXTS:
        raise ValueError(f"不支持对 .{ext} 做人脸识别")  # i18n: 识别程序单独用，不带翻译
    det, rec = _get(cfg)
    img = load_image(path)
    faces = analyze(img, det, rec)
    return {"faces": faces, "model": "buffalo_l", "image": list(img.size),
            "seconds": round(time.perf_counter() - t0, 2)}
