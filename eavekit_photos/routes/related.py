"""关联：人物、地点、事件之间，以及和站点别的资料"""

from typing import Any

from eavekit import i18n
from fastapi import APIRouter, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..album import CN, aware
from ..models import GalleryEvent, GalleryFace, GalleryPerson, GalleryPhoto, GalleryPlace
from ..text import T
from ._common import account_name


def latest(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """新的在前，没有时间的在最后。按给出去的时间排，那是只算看得到的照片的。"""
    return sorted(events, key=lambda e: (e["start_at"] is not None, e["start_at"] and e["start_at"].timestamp(), e["id"]), reverse=True)


def add(api: APIRouter, plugin: Any) -> None:
    host, lib, views = plugin.kit.host, plugin.library, plugin.views
    m = lib.model

    @api.get("/people/{person_id}/related")
    def person_related(person_id: int, user: Any = host.user("gallery:view", "gallery:people"), db: Session = host.db()):
        """人物档案：参加过的事件、去过的地点、常一起出现的人、每年的照片数，加上站点自己的资料。"""
        p = views.open(db, user, GalleryPerson, person_id, T("what.person"))
        ids = list(db.scalars(lib.visible(db, user, select(m.id).join(GalleryFace, GalleryFace.file_id == m.id)
                                          .where(GalleryFace.person_id == person_id)).distinct()))
        out: dict[str, Any] = {"events": [], "places": [], "with": [], "documents": [], "projects": [], "years": []}
        if not ids and not p.name:
            return out
        ids = ids or [-1]
        ev_rows = db.execute(select(GalleryEvent, func.count()).join(GalleryPhoto, GalleryPhoto.event_id == GalleryEvent.id)
                             .where(GalleryPhoto.file_id.in_(ids)).group_by(GalleryEvent.id)).all()
        out["events"] = latest([{**d, "photos_here": n} for d, (_, n) in zip(views.events(db, user, [e for e, _ in ev_rows]), ev_rows, strict=True)])
        pl_rows = db.execute(select(GalleryPlace, func.count()).join(GalleryPhoto, GalleryPhoto.place_id == GalleryPlace.id)
                             .where(GalleryPhoto.file_id.in_(ids)).group_by(GalleryPlace.id)
                             .order_by(func.count().desc())).all()
        out["places"] = [{**d, "photos_here": n} for d, (_, n) in zip(views.places(db, user, [pl for pl, _ in pl_rows]), pl_rows, strict=True)]
        # 同框：和他出现在同一张照片里的人
        together = func.count(func.distinct(GalleryFace.file_id))
        co = db.execute(select(GalleryPerson, together).join(GalleryFace, GalleryFace.person_id == GalleryPerson.id)
                        .where(GalleryFace.file_id.in_(ids), GalleryPerson.id != person_id, GalleryPerson.hidden.is_(False))
                        .group_by(GalleryPerson.id).order_by(together.desc()).limit(16)).all()
        out["with"] = [{**d, "together": n} for d, (_, n) in zip(views.people(db, user, [o for o, _ in co]), co, strict=True)]
        years: dict[str, int] = {}
        for t in db.scalars(select(m.taken_at).where(m.id.in_(ids))):
            y = str(aware(t).astimezone(CN).year) if t else T("date.none")
            years[y] = years.get(y, 0) + 1
        out["years"] = [{"year": i18n.local(y), "count": n} for y, n in sorted(years.items(), reverse=True)]
        names = [n for n in {p.name, account_name(plugin, db, p.user_id)} if n]
        return {**out, **lib.person_more(db, user, p, names)}

    @api.get("/places/{place_id}")
    def place_detail(place_id: int, user: Any = host.user("gallery:view"), db: Session = host.db()):
        """地点：在这里办过的事件、在这里出现过的人。"""
        out = views.place(db, user, views.open(db, user, GalleryPlace, place_id, T("what.place")))
        seen = views.seen(db, user)
        here = or_(GalleryEvent.place_id == place_id, GalleryEvent.id.in_(select(GalleryPhoto.event_id).where(GalleryPhoto.place_id == place_id)))
        evs = db.scalars(select(GalleryEvent).where(here, GalleryEvent.id.in_(select(GalleryPhoto.event_id).where(GalleryPhoto.file_id.in_(seen))))).all()
        out["events"] = latest([e for e in views.events(db, user, list(evs)) if e["place_id"] == place_id])
        if host.can(user, "gallery:people"):
            out["people"] = views.people_in(db, user, GalleryPhoto.place_id == place_id)
        return out

    @api.get("/events/{event_id}/related")
    def event_related(event_id: int, user: Any = host.user("gallery:view"), db: Session = host.db(),
                      days: int = Query(7, ge=0, le=60)):
        """事件相关的材料，由站点给。days 是事件前后算多少天。"""
        e = views.open(db, user, GalleryEvent, event_id, T("what.event"))
        names: set[str] = set()
        if host.can(user, "gallery:people"):
            names = set(db.scalars(select(GalleryPerson.name).join(GalleryFace, GalleryFace.person_id == GalleryPerson.id)
                                   .join(GalleryPhoto, GalleryPhoto.file_id == GalleryFace.file_id)
                                   .where(GalleryPhoto.event_id == event_id, GalleryPhoto.file_id.in_(views.seen(db, user)), GalleryPerson.name != "",
                                          GalleryPerson.hidden.is_(False)).distinct()))
        return {"documents": [], **lib.event_more(db, user, views.event_for_site(db, user, e), names, days)}
