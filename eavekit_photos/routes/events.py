"""事件"""

from typing import Any

from eavekit import i18n
from eavekit.words import match
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..album import CN
from ..models import GalleryEvent, GalleryPhoto, GalleryPlace
from ..text import T, every
from ._common import MergeIn


class EventIn(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    place_id: int | None = None
    project_id: int | None = None
    file_ids: list[int] = Field(default_factory=list, max_length=500)


class PhotosIn(BaseModel):
    add: list[int] = Field(default_factory=list, max_length=500)
    remove: list[int] = Field(default_factory=list, max_length=500)


def add(api: APIRouter, plugin: Any) -> None:
    host, lib, album, views = plugin.kit.host, plugin.library, plugin.album, plugin.views

    @api.get("/events")
    def events(user: Any = host.user("gallery:view"), db: Session = host.db(), q: str = "", place_id: int | None = None, year: int | None = Query(None, ge=1900, le=2200),
               page: int = Query(1, ge=1), page_size: int = Query(40, ge=1, le=200)):
        seen = views.seen(db, user)
        # 先后也只按看得到的照片排，存着的 start_at 里有看不到的
        shot = (select(GalleryPhoto.event_id.label("id"), func.min(lib.model.taken_at).label("start")).join(lib.model, lib.model.id == GalleryPhoto.file_id)
                .where(GalleryPhoto.event_id.is_not(None), GalleryPhoto.file_id.in_(seen)).group_by(GalleryPhoto.event_id).subquery())
        stmt = select(GalleryEvent).join(shot, shot.c.id == GalleryEvent.id).order_by(shot.c.start.is_(None), shot.c.start.desc(), GalleryEvent.id.desc())
        if q.strip() or place_id is not None or year is not None:  # 按这个人看到的样子来找，不然能试出看不到的照片里有什么
            got = views.found(db, user, list(db.scalars(stmt)))
            if year is not None:
                got = [e for e in got if e["start_at"] and e["start_at"].astimezone(CN).year == year]
            if place_id is not None:
                got = [e for e in got if e["place_id"] == place_id]
            if q.strip():  # 标题和说明，支持拼音和缩写
                found = {e["id"] for e in match.rank(got, q, lambda e: match.keys(*every(e["title"]), e["description"]))}
                got = [e for e in got if e["id"] in found]
            return {"total": len(got), "page": page, "page_size": page_size, "items": i18n.local(got[(page - 1) * page_size: page * page_size])}
        total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0
        rows = list(db.scalars(stmt.offset((page - 1) * page_size).limit(page_size)))
        return {"total": total, "page": page, "page_size": page_size, "items": views.events(db, user, rows)}

    @api.get("/events/{event_id}")
    def event(event_id: int, user: Any = host.user("gallery:view"), db: Session = host.db()):
        out = views.event(db, user, views.open(db, user, GalleryEvent, event_id, T("what.event")))
        if host.can(user, "gallery:people"):
            out["people"] = views.people_in(db, user, GalleryPhoto.event_id == event_id)
        return out

    @api.post("/events", status_code=201)
    def create_event(body: EventIn, user: Any = host.user("gallery:view", "gallery:edit"), db: Session = host.db()):
        """手动建事件，可以顺便把选中的照片放进去。"""
        views.check_files(db, user, body.file_ids)
        if body.place_id is not None:
            views.open(db, user, GalleryPlace, body.place_id, T("what.place"))
        title = (body.title or "").strip()
        e = GalleryEvent(title=title, auto_title=not title, description=body.description or "", place_id=body.place_id,
                         project_id=body.project_id, photo_count=0, created_by=lib.user_label(user))
        db.add(e)
        db.flush()
        if body.file_ids:
            album.move_photos(db, body.file_ids, e.id)
        else:
            album.retitle(db, e.id, e, [])
        host.audit(db, user, "gallery.event_create", e.title)
        db.commit()
        return views.event(db, user, e)

    @api.patch("/events/{event_id}")
    def update_event(event_id: int, body: EventIn, user: Any = host.user("gallery:view", "gallery:edit"), db: Session = host.db()):
        e = views.open(db, user, GalleryEvent, event_id, T("what.event"))
        data = body.model_dump(exclude_unset=True, exclude={"file_ids"})
        if "title" in data:
            t = (data["title"] or "").strip()
            e.title, e.auto_title = t, not t
        if "description" in data:
            e.description = data["description"] or ""
        if "place_id" in data:
            if data["place_id"] is not None:
                views.open(db, user, GalleryPlace, data["place_id"], T("what.place"))
            e.place_id = data["place_id"]
        if "project_id" in data:
            e.project_id = data["project_id"]
        db.flush()
        if e.auto_title:
            album.retitle(db, e.id, e)
        files = [fid for (fid,) in db.execute(select(GalleryPhoto.file_id).where(GalleryPhoto.event_id == e.id))]
        album.refresh_labels(db, files)
        host.audit(db, user, "gallery.event", e.title)
        db.commit()
        return views.event(db, user, e)

    @api.post("/events/{event_id}/photos")
    def event_photos(event_id: int, body: PhotosIn, user: Any = host.user("gallery:view", "gallery:edit"), db: Session = host.db()):
        views.open(db, user, GalleryEvent, event_id, T("what.event"))
        views.check_files(db, user, body.add)
        if body.add:
            album.move_photos(db, body.add, event_id)
        if body.remove:
            mine = [fid for (fid,) in db.execute(select(GalleryPhoto.file_id).where(
                GalleryPhoto.event_id == event_id, GalleryPhoto.file_id.in_(body.remove), GalleryPhoto.file_id.in_(views.seen(db, user))))]
            album.move_photos(db, mine, None)
        db.commit()
        e = db.get(GalleryEvent, event_id)
        return views.event(db, user, e) if e else {"deleted": True}

    @api.post("/events/{event_id}/merge")
    def merge_event(event_id: int, body: MergeIn, user: Any = host.user("gallery:view", "gallery:edit"), db: Session = host.db()):
        if event_id == body.into:
            raise HTTPException(400, i18n.local(T("self")))
        src = views.open(db, user, GalleryEvent, event_id, T("what.event"), whole=True)
        dst = views.open(db, user, GalleryEvent, body.into, T("what.event.to"))
        files = [fid for (fid,) in db.execute(select(GalleryPhoto.file_id).where(GalleryPhoto.event_id == event_id))]
        for row in db.scalars(select(GalleryPhoto).where(GalleryPhoto.event_id == event_id)):
            row.event_id, row.event_manual = dst.id, True
        if not dst.description and src.description:
            dst.description = src.description
        db.delete(src)
        db.flush()
        album.refresh_event(db, dst.id)
        album.refresh_labels(db, files)
        host.audit(db, user, "gallery.event_merge", dst.title, f"#{event_id} → #{dst.id}")
        db.commit()
        return views.event(db, user, dst)

    @api.delete("/events/{event_id}", status_code=204)
    def delete_event(event_id: int, user: Any = host.user("gallery:view", "gallery:edit"), db: Session = host.db()):
        """解散事件：照片还在，只是不再属于任何事件（也不会再被自动归回来）。"""
        e = views.open(db, user, GalleryEvent, event_id, T("what.event"), whole=True)
        files = [fid for (fid,) in db.execute(select(GalleryPhoto.file_id).where(GalleryPhoto.event_id == event_id))]
        for row in db.scalars(select(GalleryPhoto).where(GalleryPhoto.event_id == event_id)):
            row.event_id, row.event_manual = None, True
        host.audit(db, user, "gallery.event_delete", e.title)
        db.delete(e)
        db.flush()
        album.refresh_labels(db, files)
        db.commit()
