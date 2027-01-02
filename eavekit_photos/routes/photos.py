"""照片"""

from typing import Any

from eavekit import i18n
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import scenes
from ..models import GalleryEvent, GalleryFace, GalleryPerson, GalleryPhoto, GalleryPlace
from ..text import T


class PhotosPlaceIn(BaseModel):
    file_ids: list[int] = Field(min_length=1, max_length=500)
    place_id: int | None = None


def add(api: APIRouter, plugin: Any) -> None:
    host, lib, album, views = plugin.kit.host, plugin.library, plugin.album, plugin.views
    m = lib.model

    @api.get("/photos")
    def photos(user: Any = host.user("gallery:view"), db: Session = host.db(), event_id: int | None = None,
               place_id: int | None = None, person_id: int | None = None, q: str = "", no_event: bool = False,
               folder: str | None = Query(None, description="只看某个文件夹里的：文件夹 id；root = 根目录"),  # i18n: 接口文档里用
               recursive: bool = False,
               page: int = Query(1, ge=1), page_size: int = Query(60, ge=1, le=200)):
        """照片墙：按拍摄时间倒序，没有拍摄时间的按编号排在后面。recursive 时含子文件夹。"""
        stmt = lib.visible(db, user, select(m, GalleryPhoto).join(GalleryPhoto, GalleryPhoto.file_id == m.id))
        if folder is not None:
            stmt = lib.in_folder(db, user, stmt, folder, recursive)
        if event_id is not None:
            stmt = stmt.where(GalleryPhoto.event_id == event_id)
        if no_event:
            stmt = stmt.where(GalleryPhoto.event_id.is_(None))
        if place_id is not None:
            stmt = stmt.where(GalleryPhoto.place_id == place_id)
        if person_id is not None:
            if not host.can(user, "gallery:people"):
                raise HTTPException(403, i18n.local(T("people.deny")))
            stmt = stmt.where(m.id.in_(select(GalleryFace.file_id).where(GalleryFace.person_id == person_id)))
        if q.strip():
            stmt = lib.search(db, user, stmt, q, host.can(user, "gallery:people"))
        stmt = stmt.order_by(None).order_by(m.taken_at.is_(None), m.taken_at.desc(), m.id.desc())
        total = db.scalar(select(func.count()).select_from(stmt.order_by(None).with_only_columns(m.id).subquery())) or 0
        rows = db.execute(stmt.offset((page - 1) * page_size).limit(page_size)).all()
        return {"total": total, "page": page, "page_size": page_size, "items": [views.photo(i, r, user) for i, r in rows]}

    @api.get("/photos/{file_id}")
    def photo(file_id: int, user: Any = host.user("gallery:view"), db: Session = host.db()):
        """一张照片的图集信息：事件、地点、场景标签，有人物权限时还有每张脸是谁。"""
        item = db.scalar(lib.visible(db, user, select(m).where(m.id == file_id)))
        if item is None:
            raise HTTPException(404, i18n.local(T("photo.none")))
        row = db.get(GalleryPhoto, file_id)
        out = views.photo(item, row, user)
        out["scene"] = [{**t, "label": i18n.local(scenes.named(t.get("label", "")))} for t in row.scene or []] if row else []
        out["faces_done"] = bool(row and row.faces_at)
        out["scene_done"] = bool(row and row.scene_at)
        if row and row.event_id:
            ev = db.get(GalleryEvent, row.event_id)
            out["event"] = {k: v for k, v in views.event(db, user, ev).items() if k in ("id", "title")} if ev else None
        if row and row.place_id:
            pl = db.get(GalleryPlace, row.place_id)
            out["place"] = views.place(db, user, pl) if pl else None
        if host.can(user, "gallery:people"):
            faces = db.scalars(select(GalleryFace).where(GalleryFace.file_id == file_id).order_by(GalleryFace.id)).all()
            names = {p.id: p for p in db.scalars(select(GalleryPerson).where(
                GalleryPerson.id.in_([f.person_id for f in faces if f.person_id] or [-1])))}
            who = {d["id"]: d for d in views.people(db, user, list(names.values()))}
            out["faces"] = [{**views.face(f), "person": who.get(f.person_id)}
                            for f in faces]
        return out

    @api.post("/photos/place")
    def set_photos_place(body: PhotosPlaceIn, user: Any = host.user("gallery:view", "gallery:edit"), db: Session = host.db()):
        """手动指定照片的地点，没有 GPS 的照片也可以。place_id 为空 = 清掉。"""
        views.check_files(db, user, body.file_ids)
        if body.place_id is not None:
            views.open(db, user, GalleryPlace, body.place_id, T("what.place"))
        touched, left = {body.place_id}, set()
        for fid in body.file_ids:
            row = album.row(db, fid)
            touched.add(row.place_id)
            left.add((row.event_id, row.place_id))
            row.place_id, row.place_manual = body.place_id, True
        db.flush()
        for event_id, place in left:
            album.left_place(db, event_id, place)
        for pid in touched - {None}:
            album.recount_place(db, pid)
        album.refresh_labels(db, body.file_ids)
        db.commit()
        return {"ok": True}
