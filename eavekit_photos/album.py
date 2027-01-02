"""图集：把识别结果和站点的照片接起来，照片归到事件和地点，标签变了告诉站点。

人脸怎么归组在 faces.py，这里管一张照片的来去：进图集、识别完、换了内容、删掉。函数都不提交，由调用方提交。
"""

import math
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from eavekit import i18n, sql
from eavekit.words import match
from fastapi import HTTPException
from sqlalchemy import case, delete, func, select
from sqlalchemy.orm import Session

from . import faces, scenes
from .library import Library
from .models import GalleryEvent, GalleryFace, GalleryPerson, GalleryPhoto, GalleryPlace
from .text import T, every, join

CN = timezone(timedelta(hours=8))
AUTO = "自动"  # i18n: 存下来的值，自动建的事件的 created_by
KINDS = {"faces": ("gallery_faces", 1), "scene": ("gallery_scene", 0)}  # 种类 → 开关、优先级


def aware(t: datetime) -> datetime:
    """SQLite 取出来的时间没有时区，按 UTC 算。"""
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def valid_gps(g: Any) -> tuple[float, float] | None:
    """照片里的坐标，写坏的和 0,0 不要。"""
    try:
        lat, lon = float(g[0]), float(g[1])
    except (TypeError, ValueError, IndexError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return None
    return lat, lon


def place_label(p: GalleryPlace | None, gps: bool = True) -> str:
    """gps 为假时不带坐标。"""
    if p is None:
        return ""
    if p.name:
        return p.name
    if gps and p.lat is not None and p.lon is not None:
        return T("place.at", lat=f"{p.lat:.3f}", lon=f"{p.lon:.3f}")
    return T("place.none")


def day(t: datetime) -> str:
    return T("date.day", y=t.year, m=T("month", m=t.month), d=t.day)


def date_span(start: datetime | None, end: datetime | None) -> str:
    if start is None:
        return ""
    a = aware(start).astimezone(CN)
    b = aware(end or start).astimezone(CN)
    if b.date() == a.date():
        return day(a)
    if b.year != a.year:
        return T("date.years", a=day(a), b=day(b))
    if b.month != a.month:
        return T("date.months", y=a.year, m=T("month", m=a.month), d=a.day, m2=T("month", m=b.month), d2=b.day)
    return T("date.days", y=a.year, m=T("month", m=a.month), d=a.day, d2=b.day)


def span(times: Iterable[datetime | None]) -> tuple[datetime | None, datetime | None]:
    got = [aware(t) for t in times if t is not None]
    return (min(got), max(got)) if got else (None, None)


def common_place(photos: Iterable[GalleryPhoto]) -> int | None:
    """这些照片里最多的那个地点。"""
    places = Counter(p.place_id for p in photos if p.place_id)
    return places.most_common(1)[0][0] if places else None


def auto_title(start: datetime | None, end: datetime | None, place: GalleryPlace | None, photos: Iterable[GalleryPhoto]) -> str:
    """日期、地点和最多的场景。"""
    parts = [date_span(start, end), place.name if place is not None else ""]
    tags = Counter(t["label"] for p in photos for t in (p.scene or [])[:2] if t.get("label") not in ("室内", "户外"))  # i18n: 和存着的标签比
    if tags:
        parts.append(scenes.named(tags.most_common(1)[0][0]))
    return join(parts, " · ") or T("event.none")


def labels(db: Session, file_id: int) -> dict[str, Any]:
    """一张照片的标签：人物名（隐藏的不算）、地点名、事件标题、场景。

    自动拼的标题不算：里面有同一次别的照片的地点和场景，那些照片这个人不一定看得到。"""
    names = [n for (n,) in db.execute(
        select(GalleryPerson.name).join(GalleryFace, GalleryFace.person_id == GalleryPerson.id)
        .where(GalleryFace.file_id == file_id, GalleryPerson.hidden.is_(False), GalleryPerson.name != "")
        .distinct())]
    row = db.get(GalleryPhoto, file_id)
    out: dict[str, Any] = {}
    if names:
        out["people"] = sorted(names)
    if row is not None:
        if row.place_id:
            place = db.get(GalleryPlace, row.place_id)
            if place is not None and place.name:
                out["place"] = place.name
        if row.event_id:
            ev = db.get(GalleryEvent, row.event_id)
            if ev is not None and ev.title and not ev.auto_title:
                out["event"] = ev.title
            if ev is not None and ev.description:
                out["event_note"] = ev.description[:500]
        if row.scene:
            out["scenes"] = [t["label"] for t in row.scene if t.get("label")]
    return out


def find(db: Session, lib: Library, word: str, people: bool) -> list[int]:
    """人物、地点、事件、场景里有这个词的照片。站点没有自己的检索时用。"""
    out: set[int] = set()

    def add(column: Any, ids: list[int]) -> None:
        if ids:
            out.update(db.scalars(select(GalleryPhoto.file_id).where(column.in_(ids))))

    add(GalleryPhoto.place_id, match.match_ids(db, select(GalleryPlace.id, GalleryPlace.name).where(GalleryPlace.name != ""), word))
    add(GalleryPhoto.event_id, match.match_ids(db, select(GalleryEvent.id, case((GalleryEvent.auto_title, ""), else_=GalleryEvent.title), GalleryEvent.description), word))
    if people and (ids := lib.find_people(db, word)):
        out.update(db.scalars(select(GalleryFace.file_id).where(GalleryFace.person_id.in_(ids))))
    hit: dict[str, bool] = {}  # 内置标签的中英文名都找得到
    for tags in db.scalars(select(GalleryPhoto.scene).where(GalleryPhoto.scene_at.is_not(None))):
        for t in tags or []:
            if (label := t.get("label", "")) not in hit:
                hit[label] = any(word.lower() in x.lower() for x in every(scenes.named(label)))
    out.update(fid for fid, tags in db.execute(select(GalleryPhoto.file_id, GalleryPhoto.scene).where(GalleryPhoto.scene_at.is_not(None)))
               if any(hit.get(t.get("label", "")) for t in tags or []))
    return sorted(out)


class Album:
    def __init__(self, lib: Library, setting: Callable[[str], Any], root: Callable[[], Path]) -> None:
        self.lib = lib
        self.setting = setting
        self.root = root  # 放人脸小图的目录

    # ---------------- 照片 ----------------

    def row(self, db: Session, file_id: int) -> GalleryPhoto:
        row = db.get(GalleryPhoto, file_id)
        if row is None:
            row = GalleryPhoto(file_id=file_id, scene=[], face_count=0, event_manual=False, place_manual=False)
            db.add(row)
            db.flush()
        return row

    def added(self, db: Session, item: Any) -> None:
        """照片能用了：进图集，按 GPS 归地点，没识别过的去排队。重复调没关系。归事件由定时任务批量做。"""
        if not self.lib.takes(item):
            return
        row = self.row(db, item.id)
        self.assign_place(db, row, item)
        for kind, (switch, priority) in KINDS.items():
            if self.setting(switch) and getattr(row, f"{kind}_at") is None:
                self.lib.queue(db, item, kind, priority)

    def reset(self, db: Session, file_id: int) -> None:
        """要重新识别：下次 added 时会再排队。"""
        row = db.get(GalleryPhoto, file_id)
        if row is not None:
            row.faces_at = row.scene_at = None

    def replaced(self, db: Session, item: Any) -> None:
        """照片换成了另一份内容：旧图上认出的人脸、场景和按坐标归的地点作废，等 added 重新来。事件和人工指定的地点留着。"""
        row = db.get(GalleryPhoto, item.id)
        if row is None:
            return
        touched = faces.drop_faces(db, item.id, self.root())
        row.faces_at = row.scene_at = None
        row.face_count, row.scene = 0, []
        if (place := row.place_id) and not row.place_manual:  # 新的那张没有坐标时，也不能还留着旧的地点
            row.place_id = None
            db.flush()
            self.recount_place(db, place)
            self.left_place(db, row.event_id, place)
        db.flush()
        for pid in touched:
            faces.refresh_person(db, pid)
        if row.event_id:
            self.refresh_event(db, row.event_id)  # 标题里可能还有旧的地点和场景
        self.refresh_labels(db, [item.id])

    def left_place(self, db: Session, event_id: int | None, place_id: int | None) -> None:
        """有照片离开了这次事件或这个地点，先 flush 再调：事件的地点是靠它来的，就不能还留着。"""
        ev = db.get(GalleryEvent, event_id) if event_id and place_id else None
        still = select(GalleryPhoto.file_id).where(GalleryPhoto.event_id == event_id, GalleryPhoto.place_id == place_id).limit(1)
        if ev is not None and ev.place_id == place_id and db.scalar(still) is None:
            ev.place_id = None

    def forget(self, db: Session, file_id: int) -> None:
        """彻底删除照片之前：去掉它的脸和归属，人物、事件、地点重算。"""
        touched = faces.drop_faces(db, file_id, self.root())
        row = db.get(GalleryPhoto, file_id)
        ev = place = None
        if row is not None:
            ev, place = row.event_id, row.place_id
            db.delete(row)
        db.flush()
        self.left_place(db, ev, place)
        for pid in touched:
            faces.refresh_person(db, pid)
        if ev:
            self.refresh_event(db, ev)
        if place:
            self.recount_place(db, place)

    def refresh_labels(self, db: Session, file_ids: Iterable[int]) -> None:
        """重算这些照片的标签，交给站点。"""
        for fid in set(file_ids):
            item = db.get(self.lib.model, fid)
            if item is not None:
                self.lib.labels_changed(db, item, labels(db, fid))

    # ---------------- 识别结果 ----------------

    def save_faces(self, db: Session, item: Any, res: dict[str, Any]) -> int:
        """存一张照片的人脸。重做时先清掉原来的脸，人工改过的归属也会丢。"""
        root, folder = self.root(), self.lib.face_folder(item)
        n = faces.replace_faces(db, item.id, res.get("faces"), folder=root / folder if folder else None, root=root,
                                threshold=self.setting("face_threshold"), min_size=self.setting("face_min_size"))
        row = self.row(db, item.id)
        row.face_count = n
        row.faces_at = datetime.now(UTC)
        self.refresh_labels(db, [item.id])
        return n

    def save_scene(self, db: Session, item: Any, res: dict[str, Any]) -> list[dict[str, Any]]:
        tags = scenes.clean_tags(res.get("tags"))
        row = self.row(db, item.id)
        row.scene = tags
        row.scene_at = datetime.now(UTC)
        if row.event_id:
            self.retitle(db, row.event_id)
        self.refresh_labels(db, [item.id])
        return tags

    # ---------------- 人物 ----------------

    def set_face(self, db: Session, face: GalleryFace, person_id: int | None) -> None:
        """人工改一张脸的归属。person_id 为空 = 不是这个人，也不再自动归。"""
        faces.set_person(db, face, person_id)
        self.refresh_labels(db, [face.file_id])

    def merge_people(self, db: Session, src_id: int, dst_id: int) -> GalleryPerson:
        """把 src 的脸都归给 dst，删掉 src。"""
        src = db.get(GalleryPerson, src_id)
        if src is not None and src.user_id is not None:  # 账号会跟着过去，和本人选不参与排队来
            self.hold_account(db, src.user_id)
            if db.get(GalleryPerson, src_id, populate_existing=True) is None:
                raise HTTPException(404, i18n.local(T("none", what=T("what.person"))))  # 等的时候本人选了不参与，已经删掉
        dst, files = faces.merge(db, src_id, dst_id)
        self.refresh_labels(db, files)
        return dst

    def drop_person(self, db: Session, person: GalleryPerson) -> int:
        """删掉人物和他的全部人脸特征、小图，返回涉及几张照片。照片不动。"""
        files = faces.drop_person(db, person, self.root())
        faces.recount(db, files)
        self.refresh_labels(db, files)
        return len(files)

    @staticmethod
    def hold_account(db: Session, user_id: int) -> None:
        """同一个账号的关联和「不参与」排队来，提交时放开。不然两边同时点，会变成不参与了却还对应着。"""
        sql.lock(db, f"photos account {user_id}")

    def link(self, db: Session, person: GalleryPerson, user_id: int | None) -> bool:
        """把人物对应到账号，空的是解除。这个人选了不参与就不对应，返回假。"""
        if user_id is not None:
            self.hold_account(db, user_id)
            if self.lib.opted_out(db, user_id):
                return False
        person.user_id = user_id
        return True

    def opt_out(self, db: Session, user_id: int, on: bool) -> int:
        """本人选不参与，或者改回参与。返回删了几个人物，只删已经对应到这个账号的。"""
        self.hold_account(db, user_id)
        self.lib.set_opted_out(db, user_id, on)
        db.flush()
        return self.drop_account(db, user_id) if on else 0

    def drop_account(self, db: Session, user_id: int) -> int:
        """删掉对应到这个账号的人物和人脸特征，返回删了几个。账号停用很久、本人不想参与时用。"""
        rows = db.scalars(select(GalleryPerson).where(GalleryPerson.user_id == user_id)).all()
        for p in rows:
            self.drop_person(db, p)
        return len(rows)

    # ---------------- 地点 ----------------

    def assign_place(self, db: Session, row: GalleryPhoto, item: Any) -> None:
        gps = None if row.place_manual else self.lib.gps(item)
        if gps is None:
            return
        radius = self.setting("place_radius_m")
        best, best_d = None, None
        for p in db.scalars(select(GalleryPlace).where(GalleryPlace.lat.is_not(None), GalleryPlace.lon.is_not(None))):
            d = distance_m(gps[0], gps[1], p.lat, p.lon)
            if d <= (p.radius_m or radius) and (best_d is None or d < best_d):
                best, best_d = p, d
        if best is None:
            best = GalleryPlace(name="", lat=gps[0], lon=gps[1], radius_m=radius, photo_count=0)
            db.add(best)
            db.flush()
        old = row.place_id
        row.place_id = best.id
        db.flush()
        if old != best.id:
            self.left_place(db, row.event_id, old)
        for pid in {old, best.id} - {None}:
            self.recount_place(db, pid)

    def recount_place(self, db: Session, place_id: int) -> None:
        p = db.get(GalleryPlace, place_id)
        if p is not None:
            p.photo_count = db.scalar(select(func.count()).select_from(GalleryPhoto)
                                      .where(GalleryPhoto.place_id == place_id)) or 0

    # ---------------- 事件 ----------------

    def group_events(self, db: Session) -> int:
        """没归事件的照片按拍摄时间归进已有事件（时间窗口内）或开新事件。返回处理了几张。"""
        m = self.lib.model
        gap = timedelta(hours=self.setting("event_gap_hours"))
        rows = db.execute(self.lib.alive(
            select(GalleryPhoto, m.taken_at).join(m, m.id == GalleryPhoto.file_id)
            .where(GalleryPhoto.event_id.is_(None), GalleryPhoto.event_manual.is_(False), m.taken_at.is_not(None))
            .order_by(m.taken_at).limit(2000))).all()
        if not rows:
            return 0
        lo = aware(rows[0][1]) - gap
        hi = aware(rows[-1][1]) + gap
        events = list(db.scalars(select(GalleryEvent).where(GalleryEvent.start_at.is_not(None),
                                                            GalleryEvent.start_at <= hi, GalleryEvent.end_at >= lo)))
        touched: set[int] = set()
        for photo, taken in rows:
            t = aware(taken)
            hit = next((ev for ev in events if aware(ev.start_at) - gap <= t <= aware(ev.end_at) + gap), None)
            if hit is None:
                hit = GalleryEvent(title="", auto_title=True, start_at=t, end_at=t, photo_count=0, created_by=AUTO)
                db.add(hit)
                db.flush()
                events.append(hit)
            else:
                hit.start_at = min(aware(hit.start_at), t)
                hit.end_at = max(aware(hit.end_at), t)
            photo.event_id = hit.id
            touched.add(hit.id)
        db.flush()
        for eid in touched:
            self.refresh_event(db, eid)
        self.refresh_labels(db, [p.file_id for p, _ in rows])
        return len(rows)

    def refresh_event(self, db: Session, event_id: int) -> GalleryEvent | None:
        """重算事件的张数、起止时间、封面、地点和自动标题。没有照片的自动事件删掉。"""
        ev = db.get(GalleryEvent, event_id)
        if ev is None:
            return None
        m = self.lib.model
        rows = db.execute(self.lib.alive(select(GalleryPhoto, m.taken_at).join(m, m.id == GalleryPhoto.file_id)
                                         .where(GalleryPhoto.event_id == event_id))).all()
        if not rows and ev.created_by == AUTO and ev.auto_title:
            db.execute(delete(GalleryEvent).where(GalleryEvent.id == event_id))
            return None
        ev.photo_count = len(rows)
        start, end = span(t for _, t in rows)
        if start:
            ev.start_at, ev.end_at = start, end
        if ev.cover_file_id not in {p.file_id for p, _ in rows}:
            # 封面：脸最多的那张，其次最早的
            best = max(rows, key=lambda r: (r[0].face_count or 0, -(r[1].timestamp() if r[1] else 0)), default=None)
            ev.cover_file_id = best[0].file_id if best else None
        if place := common_place(p for p, _ in rows):
            ev.place_id = place
        self.retitle(db, event_id, ev, [p for p, _ in rows])
        return ev

    def retitle(self, db: Session, event_id: int, ev: GalleryEvent | None = None, photos: list[GalleryPhoto] | None = None) -> None:
        ev = ev or db.get(GalleryEvent, event_id)
        if ev is None or not ev.auto_title:
            return
        if photos is None:
            photos = list(db.scalars(select(GalleryPhoto).where(GalleryPhoto.event_id == event_id)))
        title = auto_title(ev.start_at, ev.end_at, db.get(GalleryPlace, ev.place_id) if ev.place_id else None, photos)
        if title != ev.title:
            ev.title = title
            self.refresh_labels(db, [p.file_id for p in photos])

    def move_photos(self, db: Session, file_ids: list[int], event_id: int | None) -> None:
        """人工把照片放进某个事件。event_id 为空 = 移出事件，以后也不自动归。"""
        old, left = set(), set()
        for fid in file_ids:
            row = self.row(db, fid)
            old.add(row.event_id)
            left.add((row.event_id, row.place_id))
            row.event_id, row.event_manual = event_id, True
        db.flush()
        for eid, place in left:
            self.left_place(db, eid, place)
        for eid in (old | {event_id}) - {None}:
            self.refresh_event(db, eid)
        self.refresh_labels(db, file_ids)
