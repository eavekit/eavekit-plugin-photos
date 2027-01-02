"""在本机识别照片，不用另外的显卡节点。要装 eavekit-photos[local]，第一次用会下载模型。

    look = Recognizer("models")
    plugin.save(db, "faces", item, look.run("faces", path))

ocr.py、faces.py、scene.py 和上一层的 fetch.py 不引用别的模块，节点程序可以整份抄过去用，抄了的，这里改了要跟着改。
"""

import threading
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

from . import faces, ocr, scene

TASKS: dict[str, ModuleType] = {"ocr": ocr, "faces": faces, "scene": scene}


class Recognizer:
    """work_dir 放下载的模型。threads 是占几个 CPU 核，0 就是不限。hf_endpoint 换下载场景模型的镜像站。

    各模型在进程里只装一份，所以同一个进程只建一个 Recognizer。"""

    def __init__(self, work_dir: str | Path, *, threads: int = 0, hf_endpoint: str = "", scene_model: str = "",
                 dpi: int = 200, max_pages: int = 80) -> None:
        self.cfg = SimpleNamespace(
            work_dir=Path(work_dir), ocr=SimpleNamespace(dpi=dpi, max_pages=max_pages, threads=threads),
            faces=SimpleNamespace(model_dir="", model_url="", threads=threads),
            scene=SimpleNamespace(model=scene_model, hf_endpoint=hf_endpoint))
        self._lock = threading.Lock()

    def missing(self, kind: str) -> str:
        """这种能不能做。能做返回空的，不能做返回原因。"""
        why = TASKS[kind].available()
        return f"{why.split('：pip')[0]}，先 pip install 'eavekit-photos[local]'" if why else ""  # i18n: 识别程序单独用，不带翻译

    def run(self, kind: str, path: str | Path, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """识别一个文件，结果直接交给 plugin.save。一次只做一个，会占满 CPU 或显卡。"""
        path = Path(path)
        with self._lock:
            return TASKS[kind].run(path, {"ext": path.suffix.lstrip("."), "params": params}, self.cfg)

    def share(self, models: Any) -> Any:
        """让检索按意思搜用的 Models 和场景标签共用一份图片模型，显存里不放两份。原样返回，交给 LocalEmbedder。

        两边的模型不是同一个时，各用各的。"""
        if models.image_name == (self.cfg.scene.model or scene.DEFAULT_MODEL):
            models._load_image = lambda: scene._load(self.cfg)[:2]
        return models
