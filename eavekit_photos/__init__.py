"""照片识别插件：照片里的文字、人脸、场景，把同一个人的脸归到一起，照片按时间和地点归类。接法见 README.md。

识别不在这里做，交给有显卡的电脑，或者用 local 里的在本机算。没有能识别的机器时，归地点、归事件和浏览照常。
"""

import logging
import secrets
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from eavekit import Migration, Permission, Plugin, Setting, Task
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import faces, scenes
from .album import KINDS, Album
from .drive import FromDrive
from .library import Library
from .models import Base, GalleryEvent, GalleryFace, GalleryPerson, GalleryPhoto, GalleryPlace
from .routes import build_routers
from .sign import Signer
from .text import T
from .views import Views

__all__ = ["Album", "GalleryEvent", "GalleryFace", "GalleryPerson", "GalleryPhoto", "GalleryPlace", "Library", "PhotosPlugin"]

log = logging.getLogger("eavekit.photos")
MAX_TEXT = 500_000


class PhotosPlugin(Plugin):
    """library    站点的照片，见 library.py。不给就用网盘插件里的图片
    faces_dir     放人脸小图的目录，不给就用站点的 data_dir，这时站点要有 storage 能力
    signer        给小图地址签名。不给就用启动时随机的钥匙，重启后已经打开的页面要刷新
    """

    name = "photos"
    title = "照片识别"
    tags = ("文件", "工具")
    protocol = "0.1"
    version = "0.3.3"
    project = "eavekit/eavekit-plugin-photos"
    depends = ("eavekit/eavekit-plugin-drive >=0.1.2",)  # 站点自己给照片的不用，见 __init__
    uses = ("vault", "people", "step_up")
    metadata = Base.metadata
    migrations = (Migration("face_count", faces.recount),)  # 0.3.2 以前删掉人物，照片上的张数没跟着减
    permissions = (
        Permission("gallery:view", T("perm.view"), T("gallery")),
        Permission("gallery:edit", T("perm.edit"), T("gallery")),
        Permission("gallery:people", T("perm.people"), T("gallery")),
    )
    settings = (
        Setting("gallery_faces", T("set.faces"), True),
        Setting("gallery_scene", T("set.scene"), True),
        Setting("face_threshold", T("set.same"), 0.45, T("set.same.help"), least=0.1, most=0.95),
        Setting("face_min_size", T("set.small"), 40, T("set.small.help"), unit=T("unit.px"), least=0),
        Setting("event_gap_hours", T("set.gap"), 4, T("set.gap.help"), unit=T("unit.hour"), least=0),
        Setting("place_radius_m", T("set.radius"), 500, T("set.radius.help"), unit=T("unit.m"), least=1),
        Setting("scene_labels", T("set.labels"), "", T("set.labels.help")),
    )

    def __init__(self, library: Library | None = None, *, faces_dir: Callable[[], Path] | None = None, signer: Signer | None = None) -> None:
        self.library = library = library or FromDrive()
        by_drive = isinstance(library, FromDrive)
        if not by_drive:
            self.depends = ()
        self.needs = (() if faces_dir else ("storage",)) + (("people",) if library.accounts else ()) + (("files.photos",) if by_drive else ())
        self.signer = signer or Signer(secrets.token_bytes(32))
        self.album = Album(library, lambda key: self.kit.host.setting(key),
                           faces_dir or (lambda: self.kit.host.data_dir(self.name)))
        self.views = Views(library, self.album, self.signer, lambda *a: self.kit.host.can(*a))
        self.tasks = (Task("照片归入事件", self.tick, minutes=2, title=T("task.events")),)
        self.on = {"file.derived": self.album.added, "file.replaced": self.album.replaced,
                   "file.purged": lambda db, item: self.album.forget(db, item.id)}

    def setup(self, kit: Any) -> None:
        super().setup(kit)
        self.signer.vault = lambda: kit.service("vault")
        if isinstance(self.library, FromDrive):
            self.library.kit = kit

    def routers(self):
        return build_routers(self)

    def tick(self, db: Session) -> None:
        if isinstance(self.library, FromDrive):
            self.library.catch_up(db, self.album)
            db.commit()
        n = self.album.group_events(db)
        db.commit()
        if n:
            log.info("%s 张照片归入事件", n)

    # ---------------- 识别 ----------------

    def params(self, kind: str) -> dict[str, Any] | None:
        """派任务时附带的参数。现在只有场景标签表，没设就不带，识别的一方用自带的一组。"""
        found = scenes.parse_labels(self.kit.host.setting("scene_labels")) if kind == "scene" else []
        return {"labels": found} if found else None

    def save(self, db: Session, kind: str, item: Any, res: dict[str, Any], sha256: str = "") -> bool:
        """存识别结果，kind 是 ocr、faces 或 scene，res 的格式见 README。调用方提交。

        sha256 是开始识别时那份内容的，照片有 sha256 这一列的都该给：识别到一半换了另一张，旧结果就不收，返回假。"""
        if sha256 and getattr(item, "sha256", sha256) != sha256:
            return False
        if kind == "faces":
            self.album.save_faces(db, item, res)
        elif kind == "scene":
            self.album.save_scene(db, item, res)
        elif kind == "ocr":
            text = str(res.get("text") or "").replace("\x00", "")[:MAX_TEXT]
            self.library.save_text(db, item, text, {"engine": str(res.get("engine", ""))[:60], "chars": len(text),
                                                    "seconds": res.get("seconds")})
        else:
            raise ValueError(f"无法识别的种类 {kind}")  # i18n: 写程序的人看
        return True

    def todo(self, db: Session, kind: str, limit: int = 20) -> Sequence[Any]:
        """还没做过 faces 或 scene 的照片，新的在前。没有任务队列的站点用它找活。关掉的种类是空的。"""
        switch, _ = KINDS[kind]
        if not self.kit.host.setting(switch):
            return []
        m = self.library.model
        stmt = select(m).join(GalleryPhoto, GalleryPhoto.file_id == m.id).where(getattr(GalleryPhoto, f"{kind}_at").is_(None))
        return db.scalars(self.library.alive(stmt).order_by(m.id.desc()).limit(limit)).all()
