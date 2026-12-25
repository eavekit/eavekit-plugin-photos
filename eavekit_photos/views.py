"""给前端的内容。人脸和封面只在这个人看得到原照片时才给地址，免得受限的照片从封面漏出去。"""

from collections.abc import Callable, Iterable
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .album import AUTO, Album, place_label
from .library import Library
from .models import GalleryEvent, GalleryFace, GalleryPerson, GalleryPhoto, GalleryPlace
from .sign import Signer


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

    def shown_covers(self, db: Session, user: Any, events: Iterable[GalleryEvent]) -> set[int]:
        """事件封面里这个人看得到的那些照片。"""
        ids = {e.cover_file_id for e in events if e.cover_file_id}
        if not ids:
            return set()
        m = self.lib.model
        return set(db.scalars(self.lib.visible(db, user, select(m.id).where(m.id.in_(ids)))))

    def check_files(self, db: Session, user: Any, file_ids: Iterable[int]) -> None:
        """写接口收到的照片：要存在、这个人看得到、是图片。"""
        ids = set(file_ids or [])
        if not ids:
            return
        m = self.lib.model
        if set(db.scalars(self.lib.images(self.lib.visible(db, user, select(m.id).where(m.id.in_(ids)))))) != ids:
            raise HTTPException(400, "有照片不存在、不是图片或你没有权限")

    # ---------------- 长什么样 ----------------

    def photo(self, item: Any, row: GalleryPhoto | None) -> dict[str, Any]:
        return {**self.lib.show(item), "event_id": row.event_id if row else None, "place_id": row.place_id if row else None,
                "face_count": row.face_count if row else 0,
                "scene": [t["label"] for t in (row.scene or [])[:3]] if row else []}

    def _thumb(self, face_id: int) -> str:
        return f"gallery/faces/{face_id}/thumb?k={self.signer.sign(face_id)}"

    def face(self, f: GalleryFace) -> dict[str, Any]:
        return {"id": f.id, "file_id": f.file_id, "person_id": f.person_id, "box": f.box, "score": f.score,
                "size": f.size, "manual": f.manual, "similarity": f.similarity,
                "thumb": self._thumb(f.id) if f.thumb else None}

    def person(self, p: GalleryPerson, user_name: str | None = None, *, faces: set[int]) -> dict[str, Any]:
        """faces 必须给：shown_faces 的结果，不在里面的头像不签名。"""
        cover = p.cover_face_id if p.cover_face_id and p.cover_face_id in faces else None
        return {"id": p.id, "name": p.name, "label": p.name or f"未命名 #{p.id}", "note": p.note, "user_id": p.user_id,
                "user_name": user_name, "hidden": p.hidden, "face_count": p.face_count, "photo_count": p.photo_count,
                "cover": self._thumb(cover) if cover else None}

    def event(self, e: GalleryEvent, place: GalleryPlace | None = None, *, covers: set[int]) -> dict[str, Any]:
        """covers 必须给：shown_covers 的结果，不在里面的封面不给。"""
        cover = e.cover_file_id if e.cover_file_id and e.cover_file_id in covers else None
        return {"id": e.id, "title": e.title or "未命名事件", "auto_title": e.auto_title, "description": e.description,
                "start_at": e.start_at, "end_at": e.end_at, "place_id": e.place_id,
                "place": place_label(place) if place else None, "project_id": e.project_id,
                "photo_count": e.photo_count, "auto": e.created_by == AUTO,
                "cover": self.lib.cover(cover) if cover else None}

    def place(self, p: GalleryPlace) -> dict[str, Any]:
        return {"id": p.id, "name": p.name, "label": place_label(p), "lat": p.lat, "lon": p.lon,
                "radius_m": p.radius_m, "note": p.note, "photo_count": p.photo_count}

    def people_in(self, db: Session, user: Any, *where: Any) -> list[dict[str, Any]]:
        """符合条件的照片里都有谁，出现多的在前。隐藏的不列。"""
        n = func.count(func.distinct(GalleryFace.file_id))
        rows = db.execute(select(GalleryPerson, n).join(GalleryFace, GalleryFace.person_id == GalleryPerson.id)
                          .join(GalleryPhoto, GalleryPhoto.file_id == GalleryFace.file_id)
                          .where(GalleryPerson.hidden.is_(False), *where)
                          .group_by(GalleryPerson.id).order_by(n.desc()).limit(40)).all()
        shown = self.shown_faces(db, user, [p for p, _ in rows])
        return [{**self.person(p, faces=shown), "photos_here": k} for p, k in rows]
