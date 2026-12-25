"""概览"""

from typing import Any

from fastapi import APIRouter
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import GalleryEvent, GalleryPerson, GalleryPhoto, GalleryPlace


def add(api: APIRouter, plugin: Any) -> None:
    host, lib = plugin.kit.host, plugin.library

    @api.get("/summary")
    def summary(user: Any = host.user("gallery:view"), db: Session = host.db()):
        m = lib.model
        photos = db.scalar(lib.visible(db, user, select(func.count()).select_from(GalleryPhoto)
                                       .join(m, m.id == GalleryPhoto.file_id))) or 0
        out = {"photos": photos, "queue": lib.queue_state(db),
               "events": db.scalar(select(func.count()).select_from(GalleryEvent)) or 0,
               "places": db.scalar(select(func.count()).select_from(GalleryPlace)) or 0,
               "settings": {"faces": host.setting("gallery_faces"), "scene": host.setting("gallery_scene")}}
        if host.can(user, "gallery:people"):
            out["people"] = db.scalar(select(func.count()).select_from(GalleryPerson)
                                      .where(GalleryPerson.name != "", GalleryPerson.hidden.is_(False))) or 0
            out["people_unnamed"] = db.scalar(select(func.count()).select_from(GalleryPerson)
                                              .where(GalleryPerson.name == "", GalleryPerson.face_count >= 2)) or 0
        return out
