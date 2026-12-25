"""没有自己写 Library 的站点：照片就是网盘里的图片，由网盘插件的 files.photos 能力给。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import or_, select

from .library import Library
from .models import GalleryOptOut, GalleryPhoto


class FromDrive(Library):
    """谁看得到跟网盘一样。kit 由插件在接上框架时填。"""

    kit: Any = None

    @property
    def accounts(self) -> bool:  # type: ignore[override]
        """站点查得到人，人物就能对应到账号，本人能看自己的、能选择不参与。"""
        return self.kit is not None and "people" in self.kit.host.capabilities

    def opted_out(self, db, user_id: int) -> bool:
        return db.get(GalleryOptOut, user_id) is not None

    def set_opted_out(self, db, user_id: int, on: bool) -> None:
        row = db.get(GalleryOptOut, user_id)
        if on and row is None:
            db.add(GalleryOptOut(user_id=user_id))
        elif not on and row is not None:
            db.delete(row)

    @property
    def files(self) -> Any:
        return self.kit.service("files.photos")

    @property
    def model(self) -> Any:  # type: ignore[override]
        return self.files.model

    def alive(self, stmt):
        return self.files.alive(stmt)

    def visible(self, db, user, stmt):
        return self.files.visible(db, user, stmt)

    def images(self, stmt):
        return self.files.images(stmt)

    def takes(self, item) -> bool:
        return self.files.takes(item)

    def in_folder(self, db, user, stmt, folder, recursive):
        return self.files.in_folder(db, user, stmt, folder, recursive)

    def search(self, db, user, stmt, q, people):
        """网盘里按名字、文字、地点、事件、场景找。能按人找的，再加上人名对得上的。"""
        from .album import find

        m, files = self.model, self.files
        for word in q.split():
            hits = files.search(db, self.visible(db, user, select(m)), word).with_only_columns(m.id).order_by(None)
            stmt = stmt.where(or_(m.id.in_(hits), m.id.in_(find(db, self, word, people) or [-1])))
        return stmt

    def show(self, item):
        return self.files.show(item)

    def cover(self, file_id: int):
        return {"id": file_id, "k": self.files.sign(file_id)}

    def gps(self, item):
        from .album import valid_gps

        return valid_gps(self.files.gps(item))

    def catch_up(self, db, album, limit: int = 200) -> None:
        """装上以前就在网盘里的、停用期间新传的，登记进来。"""
        m = self.model
        stmt = select(m).outerjoin(GalleryPhoto, GalleryPhoto.file_id == m.id).where(GalleryPhoto.file_id.is_(None))
        for item in db.scalars(self.images(self.alive(stmt)).order_by(m.id).limit(limit)).all():
            album.added(db, item)

    def shows_gps(self, user) -> bool:
        """和网盘一样，只给能下载原文件的人。"""
        return self.kit.host.can(user, "files:download")

    def labels_changed(self, db, item, labels) -> None:
        self.files.set_labels(db, item, labels)

    def save_text(self, db, item, text, info) -> None:
        self.files.save_text(db, item, text, info)
