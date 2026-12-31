"""人脸归人物：比较特征向量、归组、改归属、合并、删除。

只认照片编号和传进来的参数，不知道照片在哪、叫什么，也不读设置，谁用谁传。
比较特征是纯 Python，几百个人物也只要几毫秒；算特征是另外的事，见 local/ 和 README。
改完以后照片的标签由调用方刷新，见 album.py。
"""

import array
import base64
import binascii
import math
import operator
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from .models import GalleryFace, GalleryPerson, GalleryPhoto

DIM = 512
MAX_FACES = 60  # 一张照片最多收多少张脸（大合影）
MAX_THUMB = 200_000


# ---------------- 向量 ----------------

def to_vec(raw: bytes | None) -> array.array:
    v = array.array("f")
    if raw:
        v.frombytes(raw)
    return v


def dot(a: Iterable[float], b: Iterable[float]) -> float:
    return sum(map(operator.mul, a, b))


def unit(v: array.array) -> array.array:
    n = math.sqrt(dot(v, v)) or 1.0
    return array.array("f", (x / n for x in v))


def add_into(total: array.array, v: array.array, sign: float = 1.0) -> array.array:
    if not total:
        return array.array("f", (x * sign for x in v))
    return array.array("f", (a + sign * b for a, b in zip(total, v, strict=False)))


def _floats(v: Any, n: int) -> list[float]:
    try:
        out = [round(float(x), 4) for x in (v or [])][:n]
    except (TypeError, ValueError):
        return []
    return out if len(out) == n else []


# ---------------- 归组 ----------------

class People:
    """人物中心的缓存：一次处理里只从库里读一遍。"""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.centers: dict[int, array.array] = {}
        for p in db.scalars(select(GalleryPerson).where(GalleryPerson.face_count > 0)):
            v = to_vec(p.vec_sum)
            if len(v) == DIM:
                self.centers[p.id] = unit(v)

    def best(self, v: array.array) -> tuple[int | None, float]:
        best_id, best_sim = None, -1.0
        for pid, c in self.centers.items():
            sim = dot(v, c)
            if sim > best_sim:
                best_id, best_sim = pid, sim
        return best_id, best_sim

    def add(self, person: GalleryPerson, v: array.array) -> None:
        person.vec_sum = add_into(to_vec(person.vec_sum), v).tobytes()
        person.face_count = (person.face_count or 0) + 1
        self.centers[person.id] = unit(to_vec(person.vec_sum))


def assign_face(db: Session, face: GalleryFace, people: People, threshold: float, min_size: int) -> None:
    """把一张脸归到最像的人；都不够像时开一个新的（没名字的）人物，太小的脸不单独开。"""
    v = unit(to_vec(face.embedding))
    pid, sim = people.best(v)
    if pid is not None and sim >= threshold:
        person = db.get(GalleryPerson, pid)
    elif face.size >= min_size:
        person = GalleryPerson(name="", face_count=0, photo_count=0, hidden=False)
        db.add(person)
        db.flush()
        sim = 1.0
    else:
        return
    face.person_id = person.id
    face.similarity = round(sim, 4)
    people.add(person, v)
    if person.cover_face_id is None:
        person.cover_face_id = face.id


def refresh_person(db: Session, person_id: int) -> GalleryPerson | None:
    """按现有的脸重算人物的中心、数量和封面（删脸、合并、改归属之后）。没有脸了就删掉（有名字的保留）。"""
    person = db.get(GalleryPerson, person_id)
    if person is None:
        return None
    total = array.array("f")
    n, cover_ok, best = 0, False, (-1.0, None)
    files = set()
    for f in db.scalars(select(GalleryFace).where(GalleryFace.person_id == person_id)):
        total = add_into(total, unit(to_vec(f.embedding)))
        n += 1
        files.add(f.file_id)
        if f.id == person.cover_face_id:
            cover_ok = True
        q = f.size * f.score
        if q > best[0]:
            best = (q, f.id)
    if n == 0 and not person.name:
        db.delete(person)
        return None
    person.vec_sum = total.tobytes() if n else None
    person.face_count, person.photo_count = n, len(files)
    if not cover_ok:
        person.cover_face_id = best[1]
    return person


def replace_faces(db: Session, file_id: int, faces: list[dict[str, Any]] | None, *, folder: Path | None, root: Path,
                  threshold: float, min_size: int) -> int:
    """用识别出来的脸换掉这张照片原来的脸，逐张归到人物，返回收了几张。

    folder 是放头像小图的目录，为空就不存；库里记它相对 root 的路径。"""
    touched = drop_faces(db, file_id, root)
    db.flush()
    for pid in touched:
        refresh_person(db, pid)
    people = People(db)
    n = 0
    for raw in list(faces or [])[:MAX_FACES]:
        try:
            emb = base64.b64decode(raw["embedding"], validate=True)
        except (KeyError, ValueError, binascii.Error):
            continue
        if len(emb) != DIM * 4:
            continue
        face = GalleryFace(file_id=file_id, embedding=emb, box=_floats(raw.get("box"), 4),
                           kps=[_floats(p, 2) for p in (raw.get("kps") or [])[:5]],
                           score=float(raw.get("score") or 0), size=int(raw.get("size") or 0), manual=False)
        db.add(face)
        db.flush()
        if raw.get("thumb") and folder is not None:
            _save_thumb(face, raw["thumb"], folder, root)
        assign_face(db, face, people, threshold, min_size)
        n += 1
    db.flush()
    for pid in {f.person_id for f in db.scalars(select(GalleryFace).where(GalleryFace.file_id == file_id))} - {None}:
        refresh_person(db, pid)
    return n


def _save_thumb(face: GalleryFace, thumb: str, folder: Path, root: Path) -> None:
    try:
        data = base64.b64decode(thumb, validate=True)
        if data[:3] == b"\xff\xd8\xff" and len(data) < MAX_THUMB:
            p = folder / f"{face.id}.jpg"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
            face.thumb = str(p.relative_to(root))
    except (ValueError, binascii.Error, OSError):
        pass


# ---------------- 人工整理 ----------------

def person_files(db: Session, person_id: int) -> list[int]:
    return [fid for (fid,) in db.execute(select(GalleryFace.file_id).where(GalleryFace.person_id == person_id).distinct())]


def set_person(db: Session, face: GalleryFace, person_id: int | None) -> None:
    """人工改一张脸的归属，以后不再自动归。person_id 为空 = 不是这个人。"""
    before = face.person_id
    face.person_id, face.manual, face.similarity = person_id, True, None
    db.flush()
    for pid in {before, person_id} - {None}:
        refresh_person(db, pid)


def merge(db: Session, src_id: int, dst_id: int) -> tuple[GalleryPerson, list[int]]:
    """把 src 的脸都归给 dst，删掉 src。返回 dst 和涉及的照片。"""
    files = person_files(db, src_id)
    for f in db.scalars(select(GalleryFace).where(GalleryFace.person_id == src_id)):
        f.person_id = dst_id
    src = db.get(GalleryPerson, src_id)
    dst = db.get(GalleryPerson, dst_id)
    if src is not None:
        if not dst.name and src.name:
            dst.name = src.name
        if dst.user_id is None:
            dst.user_id = src.user_id
        db.delete(src)
    db.flush()
    refresh_person(db, dst_id)
    return dst, files


# ---------------- 删除 ----------------

def recount(db: Session, file_ids: Iterable[int] | None = None) -> None:
    """照片上记的张数，按还在的脸重数。不给照片就是全部。"""
    n = select(func.count()).select_from(GalleryFace).where(GalleryFace.file_id == GalleryPhoto.file_id).scalar_subquery()
    stmt = update(GalleryPhoto).where(GalleryPhoto.face_count != n).values(face_count=n)
    db.execute(stmt if file_ids is None else stmt.where(GalleryPhoto.file_id.in_(list(file_ids))))


def _drop(db: Session, face: GalleryFace, root: Path) -> None:
    """小图按记录里的路径删：照片换了内容以后，目录不在新的内容编号下面。"""
    if face.thumb:
        (root / face.thumb).unlink(missing_ok=True)
    db.delete(face)


def drop_faces(db: Session, file_id: int, root: Path) -> set[int]:
    """删掉一张照片上的人脸和小图，返回涉及的人物，调用方 flush 后逐个 refresh_person。"""
    touched = set()
    for f in db.scalars(select(GalleryFace).where(GalleryFace.file_id == file_id)).all():
        if f.person_id:
            touched.add(f.person_id)
        _drop(db, f, root)
    return touched


def drop_person(db: Session, person: GalleryPerson, root: Path) -> list[int]:
    """删掉人物和它的全部人脸特征、小图，返回涉及的照片。"""
    faces = db.scalars(select(GalleryFace).where(GalleryFace.person_id == person.id)).all()
    files = sorted({f.file_id for f in faces})
    for f in faces:
        _drop(db, f, root)
    db.delete(person)
    db.flush()
    return files
