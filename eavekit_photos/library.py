"""站点的照片。站点继承 Library，告诉插件照片在哪张表、谁看得到、怎么显示。

只有 model 和 visible 必须写，其余不写就用这里的默认做法。
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from eavekit import i18n
from eavekit.words import match
from fastapi import HTTPException
from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from .models import GalleryPerson
from .text import T

if TYPE_CHECKING:
    from .models import GalleryEvent


class Library:
    # 照片的 ORM 类，要有整数 id 和可空的 taken_at，taken_at 是拍摄时间
    model: Any = None
    # 站点有没有账号可以和人物对应。写 True 时 Host 要有 people 能力，本人能看自己的人脸数据、选择不参与
    accounts: bool = False
    # 本人能不能选择不参与。写 False 就没有这个入口，以前选过的照样算数。这样的站点要事先跟每个人说清楚会认脸
    may_opt_out: bool = True

    # ---------------- 哪些照片 ----------------

    def alive(self, stmt: Select) -> Select:
        """只留还在的照片，例如去掉回收站里的。归事件时用，不看权限。"""
        return stmt

    def visible(self, db: Session, user: Any, stmt: Select) -> Select:
        """只留这个人看得到的照片，也要去掉不在了的。权限全靠它，不能漏。stmt 里已经有 model。"""
        raise NotImplementedError

    def images(self, stmt: Select) -> Select:
        """model 里还放着别的文件时，只留图片。"""
        return stmt

    def takes(self, item: Any) -> bool:
        """这一条要不要进图集。"""
        return True

    def in_folder(self, db: Session, user: Any, stmt: Select, folder: str, recursive: bool) -> Select:
        """只留某个文件夹里的，folder 是编号，root 表示最外层。"""
        raise HTTPException(400, i18n.local(T("folder.none")))

    def search(self, db: Session, user: Any, stmt: Select, q: str, people: bool) -> Select:
        """按关键词找照片。默认在人物、地点、事件、场景里找，多个词要同时满足。people 为假时不能按人找。"""
        from .album import find

        for word in q.split():
            stmt = stmt.where(self.model.id.in_(find(db, self, word, people) or [-1]))
        return stmt

    # ---------------- 长什么样 ----------------

    def show(self, item: Any) -> dict[str, Any]:
        """照片给前端的内容，插件再补上事件、地点、场景和人脸数。"""
        return {"id": item.id, "taken_at": item.taken_at}

    def cover(self, file_id: int) -> Any:
        """事件封面给前端的内容，拼得出图片地址就行。只会用看得到的照片来调。"""
        return {"id": file_id}

    def gps(self, item: Any) -> tuple[float, float] | None:
        """纬度和经度。没有就不自动归地点。"""
        return None

    def shows_gps(self, user: Any) -> bool:
        """拍摄位置和地点的坐标给不给这个人看。"""
        return True

    def face_folder(self, item: Any) -> str | None:
        """人脸小图放在哪个子目录，相对放小图的目录。返回 None 就不存小图。"""
        return str(item.id)

    # ---------------- 识别 ----------------

    def queue(self, db: Session, item: Any, kind: str, priority: int) -> None:
        """有照片要识别，kind 是 faces 或 scene。有任务队列的站点在这里排队；没有的不用写，自己定时调 plugin.todo。"""

    def queue_state(self, db: Session) -> dict[str, dict[str, int]]:
        """排队情况，例如 {"faces": {"queued": 3}}。"""
        return {}

    def labels_changed(self, db: Session, item: Any, labels: dict[str, Any]) -> None:
        """人名、地点、事件、场景变了。要在站点自己的检索里搜到照片，就在这里存下来。

        labels 里的 people 是人脸认出的人名，只能给有人物权限的人看。"""

    def save_text(self, db: Session, item: Any, text: str, info: dict[str, Any]) -> None:
        """识别出来的文字。info 有 engine、chars、seconds。text 为空表示做过了，没有字。"""

    # ---------------- 人和别的资料 ----------------

    def user_label(self, user: Any) -> str:
        """记在手动建的事件上的名字。"""
        return str(user.id)

    def opted_out(self, db: Session, user_id: int) -> bool:
        """这个账号是不是选择了不参与人脸识别。accounts 为 True 时要写。"""
        raise NotImplementedError

    def set_opted_out(self, db: Session, user_id: int, on: bool) -> None:
        raise NotImplementedError

    def find_people(self, db: Session, q: str) -> list[int]:
        """按名字找人物，返回排好序的编号，不含隐藏的。支持拼音和缩写。"""
        return match.match_ids(db, select(GalleryPerson.id, GalleryPerson.name)
                               .where(GalleryPerson.hidden.is_(False), GalleryPerson.name != ""), q, names=True)

    def person_more(self, db: Session, user: Any, person: GalleryPerson, names: Iterable[str]) -> dict[str, Any]:
        """人物档案里站点自己的内容：提到他的材料、参与的项目。"""
        return {}

    def event_more(self, db: Session, user: Any, event: GalleryEvent, names: set[str], days: int) -> dict[str, Any]:
        """事件相关的材料。names 是在场的人，没有人物权限时是空的。"""
        return {}
