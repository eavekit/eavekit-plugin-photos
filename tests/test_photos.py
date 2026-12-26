"""照片识别插件自己的测试，照片放在一张最简单的表里。"""

import array
import base64
import io
import os
import random
from datetime import UTC, datetime, timedelta

import pytest
from eavekit import Host, Kit, Person, fit
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import DateTime, String, Text, create_engine, func, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from eavekit_photos import GalleryFace, GalleryPerson, GalleryPhoto, Library, PhotosPlugin
from eavekit_photos.models import Base as PluginBase

T0 = datetime(2026, 5, 1, 2, tzinfo=UTC)


class Base(DeclarativeBase):
    pass


class Pic(Base):
    __tablename__ = "pics"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    taken_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lat: Mapped[float | None]
    lon: Mapped[float | None]
    secret: Mapped[bool] = mapped_column(default=False)
    text: Mapped[str] = mapped_column(Text, default="")


class Who:
    def __init__(self, uid: int) -> None:
        self.id = uid


class Pics(Library):
    model = Pic
    out: set[int] = set()

    def visible(self, db, user, stmt):
        return stmt if user.id == 1 else stmt.where(Pic.secret.is_(False))

    def gps(self, item):
        return (item.lat, item.lon) if item.lat else None

    def save_text(self, db, item, text, info):
        item.text = text

    def opted_out(self, db, user_id):
        return user_id in self.out

    def set_opted_out(self, db, user_id, on):
        (self.out.add if on else self.out.discard)(user_id)


class Accounts(Pics):
    accounts = True


class Site(Host):
    capabilities = frozenset({"storage", "people"})

    def __init__(self, eng, root, settings=None):
        self.eng, self.root, self.settings = eng, root, settings or {}

    def engine(self):
        return self.eng

    def session(self):
        return Session(self.eng)

    def db(self):
        def get():
            with Session(self.eng) as db:
                yield db

        return Depends(get)

    def user(self, *perms):
        def who(x_user: int = Header(default=0)):
            if not x_user:
                raise HTTPException(401)
            if any(not self.can(Who(x_user), p) for p in perms):
                raise HTTPException(403)
            return Who(x_user)

        return Depends(who)

    def can(self, user, perm):
        return user.id == 1 or perm == "gallery:view"

    def setting(self, key, default=None):
        return self.settings.get(key, default)

    def people(self, db, ids):
        return {i: Person(i, f"账号{i}") for i in ids if i in (1, 2)}

    def data_dir(self, plugin):
        path = self.root / plugin
        path.mkdir(exist_ok=True)
        return path


class Setup:
    def __init__(self, tmp_path, library=None, **settings):
        url = os.environ.get("EAVEKIT_TEST_DB") or f"sqlite:///{tmp_path}/t.db"
        self.eng = fit(create_engine(url))
        for meta in (PluginBase.metadata, Base.metadata):
            meta.drop_all(self.eng)
        Base.metadata.create_all(self.eng)
        self.p = PhotosPlugin(library or Pics())
        self.kit = Kit(Site(self.eng, tmp_path, settings), [self.p])
        self.kit.prepare()
        app = FastAPI()
        app.include_router(self.kit.router())
        self.http = TestClient(app)

    def get(self, path, uid=1, **params):
        return self.http.get(path, params=params, headers={"X-User": str(uid)})

    def post(self, path, body, uid=1):
        return self.http.post(path, json=body, headers={"X-User": str(uid)})

    def add(self, **kw) -> int:
        with Session(self.eng) as db:
            pic = Pic(**kw)
            db.add(pic)
            db.flush()
            self.p.album.added(db, pic)
            db.commit()
            return pic.id

    def save(self, kind, pid, res):
        with Session(self.eng) as db:
            self.p.save(db, kind, db.get(Pic, pid), res)
            db.commit()

    def tick(self):
        with Session(self.eng) as db:
            self.p.tick(db)

    def count(self, model):
        with Session(self.eng) as db:
            return db.scalar(select(func.count()).select_from(model))


def face(who: int, noise: int = 0, size: int = 90) -> dict:
    r, n = random.Random(who), random.Random(noise)
    v = [r.gauss(0, 1) + n.gauss(0, 0.3) for _ in range(512)]
    buf = io.BytesIO()
    Image.new("RGB", (16, 16)).save(buf, "JPEG")
    return {"box": [0.1, 0.1, 0.3, 0.3], "kps": [], "score": 0.9, "size": size, "thumb": base64.b64encode(buf.getvalue()).decode(),
            "embedding": base64.b64encode(array.array("f", v).tobytes()).decode()}


@pytest.fixture()
def s(tmp_path):
    return Setup(tmp_path)


def test_flow(s):
    a = s.add(name="a", taken_at=T0, lat=31.27, lon=120.62)
    b = s.add(name="b", taken_at=T0 + timedelta(hours=1), lat=31.2701, lon=120.6201)
    c = s.add(name="c", taken_at=T0 + timedelta(days=3), lat=30.0, lon=120.0)
    s.tick()
    events = s.get("/gallery/events").json()["items"]
    assert [e["photo_count"] for e in events] == [1, 2] and events[1]["cover"] == {"id": a}
    assert sorted(p["photo_count"] for p in s.get("/gallery/places").json()["items"]) == [1, 2]
    s.save("faces", a, {"faces": [face(1, 1)]})
    s.save("faces", b, {"faces": [face(1, 2), face(2, 3), face(3, size=10)]})
    s.save("scene", c, {"tags": [{"label": "湖泊", "score": 0.7}]})
    s.save("ocr", c, {"text": "太湖\x00站"})
    with Session(s.eng) as db:
        assert db.get(Pic, c).text == "太湖站"
        with pytest.raises(ValueError):
            s.p.save(db, "other", db.get(Pic, c), {})
    people = s.get("/gallery/people").json()["items"]
    assert [p["face_count"] for p in people] == [2, 1]  # 太小的脸不单独开人物
    pid = people[0]["id"]
    assert s.http.patch(f"/gallery/people/{pid}", json={"name": "张三"}, headers={"X-User": "1"}).status_code == 200
    ids = lambda q, uid=1: sorted(x["id"] for x in s.get("/gallery/photos", uid, q=q).json()["items"])  # noqa: E731
    assert ids("张三") == ids("zs") == [a, b] and ids("湖泊") == [c] and ids("张三 湖泊") == []
    assert ids("张三", 2) == []  # 没有人物权限的人不能按人找
    assert s.get("/gallery/people", 2).status_code == 403 and s.get("/gallery/photos", 0).status_code == 401
    rel = s.get(f"/gallery/people/{pid}/related").json()
    assert len(rel["with"]) == 1 and rel["years"] == [{"year": "2026", "count": 2}] and rel["documents"] == []
    assert s.http.get("/" + people[0]["cover"]).status_code == 200
    assert s.http.get(f"/gallery/faces/{1}/thumb", params={"k": "坏"}).status_code == 403
    # 这个站点没有账号，不能对应，也没有本人的接口
    assert s.http.patch(f"/gallery/people/{pid}", json={"user_id": 1}, headers={"X-User": "1"}).status_code == 400
    assert s.get("/gallery/me").status_code == 404
    assert s.get("/gallery/photos", folder="1").status_code == 400


def test_todo_replace_and_forget(tmp_path):
    s = Setup(tmp_path, gallery_scene=False, scene_labels="湖泊，会议")
    a, b = s.add(taken_at=T0), s.add(taken_at=T0)
    assert s.p.params("scene") == {"labels": ["湖泊", "会议"]} and s.p.params("faces") is None

    def todo(kind):
        with Session(s.eng) as db:
            return [x.id for x in s.p.todo(db, kind)]

    assert todo("faces") == [b, a] and todo("scene") == []  # 关掉的不用做
    s.save("faces", a, {"faces": [face(1, 1), {"embedding": "坏的"}]})
    s.save("faces", b, {"faces": []})
    assert todo("faces") == [] and s.count(GalleryFace) == 1
    assert len(list(tmp_path.rglob("*.jpg"))) == 1
    with Session(s.eng) as db:  # 换了内容：旧脸作废，重新识别
        s.kit.emit("file.replaced", db, db.get(Pic, a))
        db.commit()
    assert todo("faces") == [a] and s.count(GalleryPerson) == 0 and not list(tmp_path.rglob("*.jpg"))
    s.save("faces", a, {"faces": [face(1, 1)]})
    with Session(s.eng) as db:
        s.kit.emit("file.purged", db, db.get(Pic, a))
        db.commit()
    assert [s.count(m) for m in (GalleryFace, GalleryPerson, GalleryPhoto)] == [0, 0, 1]


def test_hidden_photo_does_not_leak(s):
    a = s.add(taken_at=T0, secret=True)
    s.add(taken_at=T0)
    s.save("faces", a, {"faces": [face(1)]})
    s.tick()
    ev = s.get("/gallery/events").json()["items"][0]
    assert ev["cover"] == {"id": a}
    assert s.get(f"/gallery/events/{ev['id']}", 2).json()["cover"] == {"id": 2}  # 换成看得到的那张
    assert s.get("/gallery/photos", 2).json()["total"] == 1 and s.get(f"/gallery/photos/{a}", 2).status_code == 404


def test_opt_out(tmp_path):
    s = Setup(tmp_path, Accounts())
    a = s.add(taken_at=T0)
    s.save("faces", a, {"faces": [face(1)]})
    pid = s.get("/gallery/people").json()["items"][0]["id"]
    link = lambda uid: s.http.patch(f"/gallery/people/{pid}", json={"user_id": uid}, headers={"X-User": "1"}).status_code  # noqa: E731
    assert link(9) == 400 and link(2) == 200
    assert s.get(f"/gallery/people/{pid}").json()["user_name"] == "账号2"
    assert [p["id"] for p in s.get("/gallery/me", 2).json()["people"]] == [pid]
    assert s.post("/gallery/me/opt-out", {"on": True}, 2).json()["removed"] == 1
    assert s.count(GalleryFace) == 0 and s.count(GalleryPhoto) == 1
    s.save("faces", a, {"faces": [face(1)]})
    pid = s.get("/gallery/people").json()["items"][0]["id"]
    assert link(2) == 409


def test_recognizer_without_models(tmp_path):
    """没装识别依赖也能引用，说得清缺什么。"""
    from eavekit_photos.local import TASKS, Recognizer

    r = Recognizer(tmp_path)
    for kind in TASKS:
        assert r.missing(kind) == "" or "eavekit-photos[local]" in r.missing(kind)


def test_a_site_may_close_the_way_out(tmp_path):
    class Everyone(Accounts):
        may_opt_out = False
        out = {2}

    s = Setup(tmp_path, Everyone())
    assert s.get("/gallery/me", 2).json() == {"opt_out": True, "may_opt_out": False, "people": []}
    assert s.post("/gallery/me/opt-out", {"on": False}, 2).status_code == 404
    a = s.add(taken_at=T0)
    s.save("faces", a, {"faces": [face(1)]})
    pid = s.get("/gallery/people").json()["items"][0]["id"]
    assert s.http.patch(f"/gallery/people/{pid}", json={"user_id": 2}, headers={"X-User": "1"}).status_code == 409  # 以前选过的照样算数


def test_no_removing_without_verifying(s):
    """这个站点没有 step_up。"""
    a = s.add(taken_at=T0)
    s.save("faces", a, {"faces": [face(1)]})
    pid = s.get("/gallery/people").json()["items"][0]["id"]
    assert s.http.delete(f"/gallery/people/{pid}", headers={"X-User": "1"}).status_code == 405
