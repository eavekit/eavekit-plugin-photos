"""人物"""

from typing import Any

from eavekit import i18n, public
from eavekit.words import match
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import faces as F
from ..models import GalleryFace, GalleryPerson
from ..text import T
from ._common import MergeIn, account_name, get_or_404


class PersonIn(BaseModel):
    name: str | None = Field(default=None, max_length=64)
    note: str | None = Field(default=None, max_length=255)
    hidden: bool | None = None
    user_id: int | None = None
    cover_face_id: int | None = None


class FaceIn(BaseModel):
    # 归给某人；null = 不是这个人，也不再自动归。new_name 不为空时新建一个人物再归给他
    person_id: int | None = None
    new_name: str | None = Field(default=None, max_length=64)


def add(api: APIRouter, plugin: Any) -> None:
    host, lib, album, views = plugin.kit.host, plugin.library, plugin.album, plugin.views
    m = lib.model

    @api.get("/people")
    def people(user: Any = host.user("gallery:view", "gallery:people"), db: Session = host.db(), q: str = "",
               named: bool | None = None, hidden: bool = False, min_faces: int = Query(1, ge=1),
               page: int = Query(1, ge=1), page_size: int = Query(60, ge=1, le=200)):
        """人物：有名字的在前，按照片数排；没名字的是自动分出来的组。"""
        n = views.person_counts(db, user)
        stmt = select(GalleryPerson).join(n, n.c.id == GalleryPerson.id).where(GalleryPerson.hidden.is_(hidden), n.c.faces >= min_faces)
        if named is True:
            stmt = stmt.where(GalleryPerson.name != "")
        elif named is False:
            stmt = stmt.where(GalleryPerson.name == "")
        if q.strip():  # 支持拼音和缩写
            if hidden:
                ids = match.match_ids(db, select(GalleryPerson.id, GalleryPerson.name).where(GalleryPerson.hidden.is_(True)),
                                      q, names=True)
            else:
                ids = lib.find_people(db, q)
            stmt = stmt.where(GalleryPerson.id.in_(ids or [-1]))
        total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        stmt = stmt.order_by((GalleryPerson.name == "").asc(), n.c.photos.desc(), GalleryPerson.id)
        rows = list(db.scalars(stmt.offset((page - 1) * page_size).limit(page_size)))
        linked = [p.user_id for p in rows if p.user_id] if lib.accounts else []
        users = host.people(db, linked) if linked else {}
        return {"total": total, "page": page, "page_size": page_size,
                "items": views.people(db, user, rows, {i: u.name for i, u in users.items()})}

    @api.get("/people/{person_id}")
    def person(person_id: int, user: Any = host.user("gallery:view", "gallery:people"), db: Session = host.db(),
               page: int = Query(1, ge=1), page_size: int = Query(120, ge=1, le=300), review: bool = False):
        """人物详情和他的脸。review=true 时按相似度从低到高排，先看最可能分错的。"""
        p = views.open(db, user, GalleryPerson, person_id, T("what.person"))
        stmt = lib.visible(db, user, select(GalleryFace).join(m, m.id == GalleryFace.file_id).where(GalleryFace.person_id == person_id))
        total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
        order = (GalleryFace.similarity.is_(None), GalleryFace.similarity.asc(),) if review else (m.taken_at.is_(None), m.taken_at.desc(), GalleryFace.id.desc())
        faces = db.scalars(stmt.order_by(*order).offset((page - 1) * page_size).limit(page_size)).all()
        return {**views.people(db, user, [p], {p.user_id: account_name(plugin, db, p.user_id)})[0],
                "faces_total": total, "faces": [views.face(f) for f in faces]}

    @api.get("/people/{person_id}/similar")
    def similar(person_id: int, user: Any = host.user("gallery:view", "gallery:people"), db: Session = host.db(),
                limit: int = Query(8, ge=1, le=30)):
        """和这个人最像的其他人物，用来建议合并：被分成两组的同一个人通常排在最前面。"""
        p = views.open(db, user, GalleryPerson, person_id, T("what.person"))
        me = F.to_vec(p.vec_sum)
        if len(me) != F.DIM:
            return {"items": []}
        me, n = F.unit(me), views.person_counts(db, user)
        scored = []
        for other in db.scalars(select(GalleryPerson).join(n, n.c.id == GalleryPerson.id).where(GalleryPerson.id != person_id)):
            v = F.to_vec(other.vec_sum)
            if len(v) == F.DIM:
                scored.append((F.dot(me, F.unit(v)), other))
        scored.sort(key=lambda x: -x[0])
        floor = host.setting("face_threshold") - 0.15
        near = [(s, o) for s, o in scored[:limit] if s >= floor]
        return {"items": [{**d, "similarity": round(s, 3)} for d, (s, _) in zip(views.people(db, user, [o for _, o in near]), near, strict=True)]}

    @api.patch("/people/{person_id}")
    def update_person(person_id: int, body: PersonIn, user: Any = host.user("gallery:people", "gallery:edit"),
                      db: Session = host.db()):
        p = views.open(db, user, GalleryPerson, person_id, T("what.person"))
        data = body.model_dump(exclude_unset=True)
        if "name" in data:
            name = (data["name"] or "").strip()
            seen, empty = views.named(db, user, name, person_id) if name else (None, None)
            if seen is not None:
                raise HTTPException(409, i18n.local(T("person.taken", name=name)))
            if empty is not None:
                # 那个人一张照片都不剩了，只占着名字。只让出名字：同名的不一定是同一个人，备注和账号不能跟着过来
                db.delete(empty)
                db.flush()
            p.name = name
        if "note" in data:
            p.note = data["note"] or ""
        if "hidden" in data:
            p.hidden = bool(data["hidden"])
        if "user_id" in data:
            uid = data["user_id"]
            if uid is not None:
                if not lib.accounts or uid not in host.people(db, [uid]):
                    raise HTTPException(400, i18n.local(T("account.none")))
            if not album.link(db, p, uid):
                raise HTTPException(409, i18n.local(T("account.out")))
        if data.get("cover_face_id"):
            f = db.get(GalleryFace, data["cover_face_id"])
            if f is None or f.person_id != person_id:
                raise HTTPException(400, i18n.local(T("cover.bad")))
            views.check_files(db, user, [f.file_id])  # 不能拿自己看不到的照片里的脸当封面
            p.cover_face_id = f.id
        db.flush()
        album.refresh_labels(db, F.person_files(db, person_id))
        host.audit(db, user, "gallery.person", p.name or f"#{p.id}", str(data))
        db.commit()
        return views.people(db, user, [p])[0]

    @api.post("/people/{person_id}/merge")
    def merge_person(person_id: int, body: MergeIn, user: Any = host.user("gallery:people", "gallery:edit"),
                     db: Session = host.db()):
        if person_id == body.into:
            raise HTTPException(400, i18n.local(T("self")))
        views.open(db, user, GalleryPerson, person_id, T("what.person"))
        views.open(db, user, GalleryPerson, body.into, T("what.person.to"))
        dst = album.merge_people(db, person_id, body.into)
        host.audit(db, user, "gallery.merge_person", dst.name or f"#{dst.id}", f"#{person_id} → #{body.into}")
        db.commit()
        return views.people(db, user, [dst])[0]

    if "step_up" in host.capabilities:  # 删了找不回来，做不到重新验证身份的站点就没有这个接口
        @api.delete("/people/{person_id}")
        def delete_person(person_id: int, request: Request, user: Any = host.user("gallery:view", "gallery:people", "gallery:edit"), db: Session = host.db()):
            """删掉人物和他的人脸特征、小图，找不回来。照片不动。里面有自己看不到的照片就不许删。"""
            p = views.open(db, user, GalleryPerson, person_id, T("what.person"))
            here = select(GalleryFace.id).join(m, m.id == GalleryFace.file_id).where(GalleryFace.person_id == person_id)
            if db.scalar(lib.alive(here.where(GalleryFace.file_id.not_in(views.seen(db, user)))).limit(1)) is not None:
                raise HTTPException(403, i18n.local(T("person.hidden")))
            host.step_up(db, request, user, T("step.person"))
            name, faces = p.name or f"#{p.id}", db.scalar(select(func.count()).select_from(GalleryFace).where(GalleryFace.person_id == person_id)) or 0
            photos = album.drop_person(db, p)
            host.audit(db, user, "gallery.person_delete", name, T("log.person", faces=faces, photos=photos), request)
            db.commit()
            return {"faces": faces, "photos": photos}

    @api.post("/faces/{face_id}")
    def set_face(face_id: int, body: FaceIn, user: Any = host.user("gallery:people", "gallery:edit"), db: Session = host.db()):
        f = get_or_404(db, GalleryFace, face_id, T("what.face"))
        if db.scalar(lib.visible(db, user, select(m.id).where(m.id == f.file_id))) is None:
            raise HTTPException(404, i18n.local(T("none", what=T("what.face"))))  # 看不到照片就不能拿到脸
        pid = body.person_id
        if body.new_name and body.new_name.strip():
            name = body.new_name.strip()
            seen, empty = views.named(db, user, name)
            p = seen or empty
            if p is None:
                p = GalleryPerson(name=name, face_count=0, photo_count=0, hidden=False)
                db.add(p)
                db.flush()
            pid = p.id
        elif pid is not None:
            views.open(db, user, GalleryPerson, pid, T("what.person"))
        album.set_face(db, f, pid)
        db.commit()
        return views.face(f)

    @api.get("/faces/{face_id}/thumb", dependencies=[public("图片地址带不了登录信息，靠地址里短期有效的签名")])
    def face_thumb(face_id: int, db: Session = host.db(), k: str = ""):
        if not plugin.signer.check(face_id, k):
            raise HTTPException(403, i18n.local(T("link.old")))
        f = db.get(GalleryFace, face_id)
        if f is None or not f.thumb:
            raise HTTPException(404, i18n.local(T("thumb.none")))
        p = album.root() / f.thumb
        if not p.is_file():
            raise HTTPException(404, i18n.local(T("thumb.none")))
        return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})
