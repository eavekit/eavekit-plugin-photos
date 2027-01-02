"""给前端的内容。人脸和封面只在这个人看得到原照片时才给地址，免得受限的照片从封面漏出去。"""

from collections.abc import Callable, Iterable
from typing import Any

from eavekit import i18n
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import scenes
from .album import AUTO, Album, auto_title, common_place, place_label, span
from .library import Library
from .models import GalleryEvent, GalleryFace, GalleryPerson, GalleryPhoto, GalleryPlace
from .sign import Signer
from .text import T


class Views:
    def __init__(self, lib: Library, album: Album, signer: Signer, can: Callable[[Any, str], bool]) -> None:
        self.lib, self.album, self.signer, self.can = lib, album, signer, can

    # ---------------- 能看哪些 ----------------

    def shown_faces(self, db: Session, user: Any, people: Iterable[GalleryPerson | None]) -> set[int]:
        """人物头像里这个人看得到原照片的那些。"""
        ids = {p.cover_face_id for p in people if p is not None and p.cover_face_id}
        if not ids:
            return set()
        m = self.lib.model
        q = select(GalleryFace.id).join(m, m.id == GalleryFace.file_id).where(GalleryFace.id.in_(ids))
        return set(db.scalars(self.lib.visible(db, user, q)))

    def seen(self, db: Session, user: Any) -> Any:
        """图集里这个人看得到的照片，只选编号。事件、地点、人物都从它推，看不到的照片什么也不能露出来。"""
        m = self.lib.model
        return self.lib.visible(db, user, select(m.id).join(GalleryPhoto, GalleryPhoto.file_id == m.id))

    def unseen(self, db: Session, user: Any, column: Any, ids: Iterable[int]) -> set[int]:
        """这些事件或地点里，还有看不到的照片的那些。column 是 GalleryPhoto.event_id 或 place_id。回收站里的不算。"""
        m = self.lib.model
        q = select(column).join(m, m.id == GalleryPhoto.file_id).where(column.in_(list(ids)), GalleryPhoto.file_id.not_in(self.seen(db, user)))
        return set(db.scalars(self.lib.alive(q)))

    def open(self, db: Session, user: Any, model: type, id: int, what: str, whole: bool = False) -> Any:
        """取一个事件、地点或人物。里面没有看得到的照片就当不存在；还空着的、手工建的事件和地点可以打开。

        whole 是要整个动它，例如解散、合并：里面有看不到的照片就不许。"""
        obj = db.get(model, id)
        if obj is None:
            raise HTTPException(404, i18n.local(T("none", what=what)))
        table = GalleryFace if model is GalleryPerson else GalleryPhoto
        column = {GalleryPerson: GalleryFace.person_id, GalleryEvent: GalleryPhoto.event_id, GalleryPlace: GalleryPhoto.place_id}[model]
        if db.scalar(select(table.file_id).where(column == id, table.file_id.in_(self.seen(db, user))).limit(1)) is None:
            if db.scalar(select(table.file_id).where(column == id).limit(1)) is not None or model is GalleryPerson or getattr(obj, "created_by", "") == AUTO:
                raise HTTPException(404, i18n.local(T("none", what=what)))
        if whole and self.unseen(db, user, column, [id]):
            raise HTTPException(403, i18n.local(T("whole", what=what)))
        return obj

    def places_open(self, db: Session, user: Any, ids: Iterable[int]) -> set[int]:
        """这些地点里这个人打得开的，和 open 一样：有看得到的照片，或者还空着。"""
        ids = set(ids)
        used = set(db.scalars(select(GalleryPhoto.place_id).where(GalleryPhoto.place_id.in_(ids)).distinct())) if ids else set()
        if not used:
            return ids
        return ids - used | set(db.scalars(select(GalleryPhoto.place_id).where(GalleryPhoto.place_id.in_(used), GalleryPhoto.file_id.in_(self.seen(db, user))).distinct()))

    def named(self, db: Session, user: Any, name: str, but: int | None = None) -> tuple[GalleryPerson | None, GalleryPerson | None]:
        """叫这个名字的人物：（看得到的，一张脸都没有了的）。but 是不算的那个。

        只在看不到的照片里的当没有，会多出一个同名的：说出来，或者归到他名下，就知道有这个人了。"""
        people = select(GalleryPerson).where(GalleryPerson.name == name, GalleryPerson.id != (but or 0)).order_by(GalleryPerson.id).limit(1)
        faces = select(GalleryFace.id).where(GalleryFace.person_id == GalleryPerson.id)
        return db.scalar(people.where(faces.where(GalleryFace.file_id.in_(self.seen(db, user))).exists())), db.scalar(people.where(~faces.exists()))

    def check_files(self, db: Session, user: Any, file_ids: Iterable[int]) -> None:
        """写接口收到的照片：要存在、这个人看得到、是图片。"""
        ids = set(file_ids or [])
        if not ids:
            return
        m = self.lib.model
        if set(db.scalars(self.lib.images(self.lib.visible(db, user, select(m.id).where(m.id.in_(ids)))))) != ids:
            raise HTTPException(400, i18n.local(T("files.bad")))

    # ---------------- 长什么样 ----------------

    def photo(self, item: Any, row: GalleryPhoto | None, user: Any) -> dict[str, Any]:
        out = self.lib.show(item)
        if not self.lib.shows_gps(user):
            out.pop("gps", None)
        return {**out, "event_id": row.event_id if row else None, "place_id": row.place_id if row else None,
                "face_count": row.face_count if row else 0,
                "scene": [i18n.local(scenes.named(t["label"])) for t in (row.scene or [])[:3]] if row else []}

    def _thumb(self, face_id: int) -> str:
        return f"gallery/faces/{face_id}/thumb?k={self.signer.sign(face_id)}"

    def face(self, f: GalleryFace) -> dict[str, Any]:
        return {"id": f.id, "file_id": f.file_id, "person_id": f.person_id, "box": f.box, "score": f.score,
                "size": f.size, "manual": f.manual, "similarity": f.similarity,
                "thumb": self._thumb(f.id) if f.thumb else None}

    def person(self, p: GalleryPerson, user_name: str | None = None, *, faces: set[int], count: tuple[int, int]) -> dict[str, Any]:
        """faces 是 shown_faces 的结果，不在里面的头像不签名。count 是看得到的（脸数，照片数）。"""
        cover = p.cover_face_id if p.cover_face_id and p.cover_face_id in faces else None
        return {"id": p.id, "name": p.name, "label": p.name or i18n.local(T("person.none", id=p.id)), "note": p.note, "user_id": p.user_id,
                "user_name": user_name, "hidden": p.hidden, "face_count": count[0], "photo_count": count[1],
                "cover": self._thumb(cover) if cover else None}

    def person_counts(self, db: Session, user: Any) -> Any:
        """子查询：每个人物有几张脸、在几张照片里，只数看得到的。"""
        return (select(GalleryFace.person_id.label("id"), func.count().label("faces"), func.count(func.distinct(GalleryFace.file_id)).label("photos"))
                .where(GalleryFace.person_id.is_not(None), GalleryFace.file_id.in_(self.seen(db, user))).group_by(GalleryFace.person_id).subquery())

    def people(self, db: Session, user: Any, people: list[GalleryPerson], user_names: dict[int, str] | None = None) -> list[dict[str, Any]]:
        n = self.person_counts(db, user)
        counts = {r.id: (r.faces, r.photos) for r in db.execute(select(n).where(n.c.id.in_([p.id for p in people] or [-1])))}
        shown = self.shown_faces(db, user, people)
        return [self.person(p, (user_names or {}).get(p.user_id), faces=shown, count=counts.get(p.id, (0, 0))) for p in people]

    def events(self, db: Session, user: Any, events: list[GalleryEvent]) -> list[dict[str, Any]]:
        return i18n.local(self.found(db, user, events))

    def found(self, db: Session, user: Any, events: list[GalleryEvent]) -> list[dict[str, Any]]:
        """还没换语言的，按标题找时用。

        时间、地点、封面、张数和自动标题，一律现按看得到的照片算，不用存着的：那里面可能有受限的、回收站里的照片带来的。

        人写的标题和说明照给。事件上存着的地点，照片里都没有的就是人指定的，这个人打得开那个地点才给，打不开就还按看得到的照片算。"""
        m, ids = self.lib.model, [e.id for e in events] or [-1]
        rows: dict[int, list[Any]] = {}
        for r in db.execute(select(GalleryPhoto, m.taken_at).join(m, m.id == GalleryPhoto.file_id)
                            .where(GalleryPhoto.event_id.in_(ids), GalleryPhoto.file_id.in_(self.seen(db, user)))):
            rows.setdefault(r[0].event_id, []).append(r)
        from_photos = {(r.event_id, r.place_id) for r in db.execute(select(GalleryPhoto.event_id, GalleryPhoto.place_id).where(GalleryPhoto.event_id.in_(ids)))}
        wanted = {e.place_id for e in events} | {p.place_id for rs in rows.values() for p, _ in rs}
        by_hand = self.places_open(db, user, {e.place_id for e in events if e.place_id and (e.id, e.place_id) not in from_photos})
        places = {p.id: p for p in db.scalars(select(GalleryPlace).where(GalleryPlace.id.in_([i for i in wanted if i] or [-1])))}
        gps = self.lib.shows_gps(user)
        out = []
        for e in events:
            mine = rows.get(e.id, [])
            shot = {p.file_id for p, _ in mine}
            cover = e.cover_file_id if e.cover_file_id in shot else next(iter(sorted(shot)), None)
            start, end = span([t for _, t in mine])
            as_shot = (e.id, e.place_id) in from_photos or (e.place_id and e.place_id not in by_hand)
            place = places.get(common_place([p for p, _ in mine]) if as_shot else e.place_id)
            title = auto_title(start, end, place, [p for p, _ in mine]) if e.auto_title else e.title
            out.append({"id": e.id, "title": title or T("event.none"), "auto_title": e.auto_title, "description": e.description,
                        "start_at": start, "end_at": end, "place_id": place.id if place else None,
                        "place": place_label(place, gps) if place else None, "project_id": e.project_id,
                        "photo_count": len(mine), "auto": e.created_by == AUTO, "cover": self.lib.cover(cover) if cover else None})
        return out

    def event(self, db: Session, user: Any, e: GalleryEvent) -> dict[str, Any]:
        return self.events(db, user, [e])[0]

    def event_for_site(self, db: Session, user: Any, e: GalleryEvent) -> GalleryEvent:
        """交给站点找材料的事件：另做一份，时间、地点、标题、封面和张数换成这个人看得到的。不在会话里，改了也不会存。"""
        shown = self.found(db, user, [e])[0]
        bare = any(t is not None and t.tzinfo is None for t in (e.start_at, e.end_at))  # 有的数据库取出来不带时区，保持原样
        start, end = (t.replace(tzinfo=None) if t and bare else t for t in (shown["start_at"], shown["end_at"]))
        cover = e.cover_file_id if db.scalar(self.seen(db, user).where(GalleryPhoto.file_id == e.cover_file_id)) else None
        return GalleryEvent(**{c.key: getattr(e, c.key) for c in GalleryEvent.__table__.columns} | {
            "title": shown["title"], "start_at": start, "end_at": end, "place_id": shown["place_id"], "photo_count": shown["photo_count"], "cover_file_id": cover})

    def places(self, db: Session, user: Any, places: list[GalleryPlace]) -> list[dict[str, Any]]:
        """坐标只给看得到拍摄位置的人，张数只数看得到的。"""
        counts = dict(db.execute(select(GalleryPhoto.place_id, func.count()).where(
            GalleryPhoto.place_id.in_([p.id for p in places] or [-1]), GalleryPhoto.file_id.in_(self.seen(db, user))).group_by(GalleryPhoto.place_id)).all())
        gps = self.lib.shows_gps(user)
        return [{"id": p.id, "name": p.name, "label": i18n.local(place_label(p, gps)), "lat": p.lat if gps else None, "lon": p.lon if gps else None,
                 "radius_m": p.radius_m, "note": p.note, "photo_count": counts.get(p.id, 0)} for p in places]

    def place(self, db: Session, user: Any, p: GalleryPlace) -> dict[str, Any]:
        return self.places(db, user, [p])[0]

    def people_in(self, db: Session, user: Any, *where: Any) -> list[dict[str, Any]]:
        """符合条件、看得到的照片里都有谁，出现多的在前。隐藏的不列。"""
        n = func.count(func.distinct(GalleryFace.file_id))
        rows = db.execute(select(GalleryPerson, n).join(GalleryFace, GalleryFace.person_id == GalleryPerson.id)
                          .join(GalleryPhoto, GalleryPhoto.file_id == GalleryFace.file_id)
                          .where(GalleryPerson.hidden.is_(False), GalleryFace.file_id.in_(self.seen(db, user)), *where)
                          .group_by(GalleryPerson.id).order_by(n.desc()).limit(40)).all()
        return [{**d, "photos_here": k} for d, (_, k) in zip(self.people(db, user, [p for p, _ in rows]), rows, strict=True)]
