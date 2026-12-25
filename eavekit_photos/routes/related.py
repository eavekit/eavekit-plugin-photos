"""关联：人物、地点、事件之间，以及和站点别的资料"""

from typing import Any

from fastapi import APIRouter, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..album import CN, aware
from ..models import GalleryEvent, GalleryFace, GalleryPerson, GalleryPhoto, GalleryPlace
from ._common import account_name, get_or_404


def add(api: APIRouter, plugin: Any) -> None:
    host, lib, views = plugin.kit.host, plugin.library, plugin.views
    m = lib.model

    @api.get("/people/{person_id}/related")
    def person_related(person_id: int, user: Any = host.user("gallery:view", "gallery:people"), db: Session = host.db()):
        """人物档案：参加过的事件、去过的地点、常一起出现的人、每年的照片数，加上站点自己的资料。"""
        p = get_or_404(db, GalleryPerson, person_id, "人物")
        ids = list(db.scalars(lib.visible(db, user, select(m.id).join(GalleryFace, GalleryFace.file_id == m.id)
                                          .where(GalleryFace.person_id == person_id)).distinct()))
        out: dict[str, Any] = {"events": [], "places": [], "with": [], "documents": [], "projects": [], "years": []}
        if not ids and not p.name:
            return out
        ids = ids or [-1]
        ev_rows = db.execute(select(GalleryEvent, func.count()).join(GalleryPhoto, GalleryPhoto.event_id == GalleryEvent.id)
                             .where(GalleryPhoto.file_id.in_(ids)).group_by(GalleryEvent.id)
                             .order_by(GalleryEvent.start_at.desc().nulls_last())).all()
        places = {pl.id: pl for pl in db.scalars(select(GalleryPlace).where(
            GalleryPlace.id.in_([e.place_id for e, _ in ev_rows if e.place_id] or [-1])))}
        covers = views.shown_covers(db, user, [e for e, _ in ev_rows])
        out["events"] = [{**views.event(e, places.get(e.place_id), covers=covers), "photos_here": n} for e, n in ev_rows]
        pl_rows = db.execute(select(GalleryPlace, func.count()).join(GalleryPhoto, GalleryPhoto.place_id == GalleryPlace.id)
                             .where(GalleryPhoto.file_id.in_(ids)).group_by(GalleryPlace.id)
                             .order_by(func.count().desc())).all()
        out["places"] = [{**views.place(pl), "photos_here": n} for pl, n in pl_rows]
        # 同框：和他出现在同一张照片里的人
        together = func.count(func.distinct(GalleryFace.file_id))
        co = db.execute(select(GalleryPerson, together).join(GalleryFace, GalleryFace.person_id == GalleryPerson.id)
                        .where(GalleryFace.file_id.in_(ids), GalleryPerson.id != person_id, GalleryPerson.hidden.is_(False))
                        .group_by(GalleryPerson.id).order_by(together.desc()).limit(16)).all()
        shown = views.shown_faces(db, user, [o for o, _ in co])
        out["with"] = [{**views.person(o, faces=shown), "together": n} for o, n in co]
        years: dict[str, int] = {}
        for t in db.scalars(select(m.taken_at).where(m.id.in_(ids))):
            y = str(aware(t).astimezone(CN).year) if t else "没有时间"
            years[y] = years.get(y, 0) + 1
        out["years"] = [{"year": y, "count": n} for y, n in sorted(years.items(), reverse=True)]
        names = [n for n in {p.name, account_name(plugin, db, p.user_id)} if n]
        return {**out, **lib.person_more(db, user, p, names)}

    @api.get("/places/{place_id}")
    def place_detail(place_id: int, user: Any = host.user("gallery:view"), db: Session = host.db()):
        """地点：在这里办过的事件、在这里出现过的人。"""
        pl = get_or_404(db, GalleryPlace, place_id, "地点")
        out = views.place(pl)
        evs = db.scalars(select(GalleryEvent).where(GalleryEvent.place_id == place_id, GalleryEvent.photo_count > 0)
                         .order_by(GalleryEvent.start_at.desc().nulls_last())).all()
        covers = views.shown_covers(db, user, evs)
        out["events"] = [views.event(e, pl, covers=covers) for e in evs]
        if host.can(user, "gallery:people"):
            out["people"] = views.people_in(db, user, GalleryPhoto.place_id == place_id)
        return out

    @api.get("/events/{event_id}/related")
    def event_related(event_id: int, user: Any = host.user("gallery:view"), db: Session = host.db(),
                      days: int = Query(7, ge=0, le=60)):
        """事件相关的材料，由站点给。days 是事件前后算多少天。"""
        e = get_or_404(db, GalleryEvent, event_id, "事件")
        names: set[str] = set()
        if host.can(user, "gallery:people"):
            names = set(db.scalars(select(GalleryPerson.name).join(GalleryFace, GalleryFace.person_id == GalleryPerson.id)
                                   .join(GalleryPhoto, GalleryPhoto.file_id == GalleryFace.file_id)
                                   .where(GalleryPhoto.event_id == event_id, GalleryPerson.name != "",
                                          GalleryPerson.hidden.is_(False)).distinct()))
        return {"documents": [], **lib.event_more(db, user, e, names, days)}
