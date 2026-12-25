"""概览"""

from typing import Any

from fastapi import APIRouter
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import GalleryPerson, GalleryPhoto


def add(api: APIRouter, plugin: Any) -> None:
    host, lib, views = plugin.kit.host, plugin.library, plugin.views

    @api.get("/summary")
    def summary(user: Any = host.user("gallery:view"), db: Session = host.db()):
        mine = GalleryPhoto.file_id.in_(views.seen(db, user))
        photos = db.scalar(select(func.count()).select_from(GalleryPhoto).where(mine)) or 0
        out = {"photos": photos, "queue": lib.queue_state(db),
               "events": db.scalar(select(func.count(func.distinct(GalleryPhoto.event_id))).where(mine)) or 0,
               "places": db.scalar(select(func.count(func.distinct(GalleryPhoto.place_id))).where(mine)) or 0,
               "settings": {"faces": host.setting("gallery_faces"), "scene": host.setting("gallery_scene")}}
        if host.can(user, "gallery:people"):
            n = views.person_counts(db, user)
            people = select(func.count()).select_from(GalleryPerson).join(n, n.c.id == GalleryPerson.id)
            out["people"] = db.scalar(people.where(GalleryPerson.name != "", GalleryPerson.hidden.is_(False))) or 0
            out["people_unnamed"] = db.scalar(people.where(GalleryPerson.name == "", n.c.faces >= 2)) or 0
        return out
