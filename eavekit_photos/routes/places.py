"""地点"""

from typing import Any

from eavekit.words import match
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import GalleryEvent, GalleryPhoto, GalleryPlace
from ._common import MergeIn, get_or_404


class PlaceIn(BaseModel):
    name: str | None = Field(default=None, max_length=100)
    note: str | None = Field(default=None, max_length=255)
    radius_m: int | None = Field(default=None, ge=50, le=20000)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lon: float | None = Field(default=None, ge=-180, le=180)


def add(api: APIRouter, plugin: Any) -> None:
    host, album, views = plugin.kit.host, plugin.album, plugin.views

    @api.get("/places")
    def places(user: Any = host.user("gallery:view"), db: Session = host.db(), q: str = ""):
        stmt = select(GalleryPlace).where(GalleryPlace.photo_count > 0)
        if q.strip():  # 支持拼音和缩写
            stmt = stmt.where(GalleryPlace.id.in_(match.match_ids(db, select(GalleryPlace.id, GalleryPlace.name), q) or [-1]))
        rows = db.scalars(stmt.order_by((GalleryPlace.name == "").asc(), GalleryPlace.photo_count.desc())).all()
        return {"items": [views.place(p) for p in rows]}

    @api.post("/places", status_code=201)
    def create_place(body: PlaceIn, user: Any = host.user("gallery:view", "gallery:edit"), db: Session = host.db()):
        """手动建地点（没有 GPS 的照片可以手动指到这里）。"""
        if not (body.name or "").strip():
            raise HTTPException(400, "地点要有名字")
        p = GalleryPlace(name=body.name.strip(), note=body.note or "", lat=body.lat, lon=body.lon,
                         radius_m=body.radius_m or host.setting("place_radius_m"), photo_count=0)
        db.add(p)
        db.commit()
        return views.place(p)

    @api.patch("/places/{place_id}")
    def update_place(place_id: int, body: PlaceIn, user: Any = host.user("gallery:view", "gallery:edit"), db: Session = host.db()):
        p = get_or_404(db, GalleryPlace, place_id, "地点")
        data = body.model_dump(exclude_unset=True)
        if "name" in data:
            p.name = (data["name"] or "").strip()
        if "note" in data:
            p.note = data["note"] or ""
        if data.get("radius_m"):
            p.radius_m = data["radius_m"]
        db.flush()
        files = [fid for (fid,) in db.execute(select(GalleryPhoto.file_id).where(GalleryPhoto.place_id == place_id))]
        for e in db.scalars(select(GalleryEvent).where(GalleryEvent.place_id == place_id)):
            album.retitle(db, e.id, e)
        album.refresh_labels(db, files)
        host.audit(db, user, "gallery.place", p.name)
        db.commit()
        return views.place(p)

    @api.post("/places/{place_id}/merge")
    def merge_place(place_id: int, body: MergeIn, user: Any = host.user("gallery:view", "gallery:edit"), db: Session = host.db()):
        if place_id == body.into:
            raise HTTPException(400, "不能合并到自己")
        src = get_or_404(db, GalleryPlace, place_id, "地点")
        dst = get_or_404(db, GalleryPlace, body.into, "目标地点")
        files = []
        for row in db.scalars(select(GalleryPhoto).where(GalleryPhoto.place_id == place_id)):
            row.place_id = dst.id
            files.append(row.file_id)
        for e in db.scalars(select(GalleryEvent).where(GalleryEvent.place_id == place_id)):
            e.place_id = dst.id
        if not dst.name and src.name:
            dst.name = src.name
        db.delete(src)
        db.flush()
        album.recount_place(db, dst.id)
        for e in db.scalars(select(GalleryEvent).where(GalleryEvent.place_id == dst.id)):
            album.retitle(db, e.id, e)
        album.refresh_labels(db, files)
        db.commit()
        return views.place(dst)
