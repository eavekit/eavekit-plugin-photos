"""几个接口文件共用的小工具。"""

from typing import Any

from eavekit import i18n
from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..text import T


class MergeIn(BaseModel):
    into: int


def get_or_404(db: Session, model: Any, oid: int, what: str) -> Any:
    obj = db.get(model, oid)
    if obj is None:
        raise HTTPException(404, i18n.local(T("none", what=what)))
    return obj


def account_name(plugin: Any, db: Session, user_id: int | None) -> str | None:
    """人物对应的账号叫什么。"""
    if not user_id or not plugin.library.accounts:
        return None
    who = plugin.kit.host.people(db, [user_id]).get(user_id)
    return who.name if who else None
