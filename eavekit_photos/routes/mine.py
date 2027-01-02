"""本人的人脸数据：看自己对应到的人物、解除对应、选择不参与人脸识别。登录了就能用，只管自己。"""

from typing import Any

from eavekit import i18n
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..faces import person_files
from ..models import GalleryPerson
from ..text import T


class OptIn(BaseModel):
    on: bool


def add(api: APIRouter, plugin: Any) -> None:
    host, lib, album = plugin.kit.host, plugin.library, plugin.album

    @api.get("/me")
    def my_faces(user: Any = host.user(), db: Session = host.db()):
        return {"opt_out": lib.opted_out(db, user.id), "may_opt_out": lib.may_opt_out,
                "people": [{"id": p.id, "name": p.name, "face_count": p.face_count, "photo_count": p.photo_count, "hidden": p.hidden}
                           for p in db.scalars(select(GalleryPerson).where(GalleryPerson.user_id == user.id))]}

    @api.post("/me/unbind/{person_id}")
    def unbind_me(person_id: int, request: Request, user: Any = host.user(), db: Session = host.db()):
        p = db.get(GalleryPerson, person_id)
        if p is None or p.user_id != user.id:
            raise HTTPException(404, i18n.local(T("me.not")))
        p.user_id = None
        db.flush()
        album.refresh_labels(db, person_files(db, person_id))
        host.audit(db, user, "gallery.self_unbind", p.name or f"#{p.id}", request=request)
        db.commit()
        return {"ok": True}

    if not lib.may_opt_out:
        return

    @api.post("/me/opt-out")
    def set_opt_out(body: OptIn, request: Request, user: Any = host.user(), db: Session = host.db()):
        """on=true：删掉已经对应到你的人物和人脸特征，以后不能再对应到你；on=false：以后可以再对应，已删的不会回来。
        没对应上的删不到，note 里说明，页面要显示给他看。

        照片不动。新照片里同一个人还会被分到一个没名字的组，但没人能把它对应到这个账号。"""
        n = album.opt_out(db, user.id, body.on)
        host.audit(db, user, "gallery.opt_out", T("log.out") if body.on else T("log.in"), T("log.people", n=n), request)
        db.commit()
        note = ""
        if body.on:
            note = i18n.local(T("note.gone", n=n) if n else T("note.none"))
        return {"opt_out": body.on, "removed": n, "note": note}
