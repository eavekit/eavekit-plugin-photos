"""和真的网盘装在一起，照片就是网盘里的图片，站点一行代码不用写。"""

import io

import pytest
from eavekit import Kit, KitError, testing
from eavekit_drive import DrivePlugin
from eavekit_drive.models import FileItem
from eavekit_drive.ports import rt
from PIL import Image
from sqlalchemy import func, select
from test_photos import face

from eavekit_photos import GalleryFace, GalleryPhoto, PhotosPlugin
from eavekit_photos.sign import Signer

PLAIN = "files:view files:upload files:delete gallery:view"
BOSS = f"{PLAIN} files:edit files:restricted files:purge gallery:edit gallery:people"


@pytest.fixture
def lab(tmp_path):
    old = dict(vars(rt))
    with testing.lab(tmp_path, DrivePlugin(), PhotosPlugin(), capabilities={"storage", "step_up"}) as it:
        it.photos = it.kit.plugins[1]
        yield it
    vars(rt).clear()
    vars(rt).update(old)


def up(me, name, color="teal", **form):
    out = io.BytesIO()
    Image.new("RGB", (60, 40), color).save(out, "PNG")
    r = me.post("/files", files={"file": (name, out.getvalue())}, data=form)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def seen(me, **params):
    return {x["id"] for x in me.get("/gallery/photos", params=params).json()["items"]}


def run(lab):
    rt.queue.run_pending()
    with lab.site.session() as db:
        lab.photos.tick(db)


def test_photos_are_the_pictures_in_the_drive(lab):
    boss, ann = lab.client(BOSS), lab.client(PLAIN, 2)
    secret = boss.post("/files/folders", json={"name": "内部", "restricted": True}).json()["id"]
    a, b = up(ann, "湖边.png"), up(boss, "内部.png", "red", folder_id=secret)
    boss.post("/files", files={"file": ("笔记.txt", b"x")})
    run(lab)
    assert seen(ann) == {a} and seen(boss) == {a, b} == {a} | seen(boss, folder=secret)
    assert ann.get(f"/gallery/photos/{b}").status_code == 404 and ann.get("/gallery/photos", params={"folder": secret}).status_code == 404
    with lab.site.session() as db:
        for i, who in ((a, 1), (b, 2)):
            lab.photos.save(db, "faces", db.get(FileItem, i), {"faces": [face(who)]})
        lab.photos.save(db, "scene", db.get(FileItem, a), {"tags": [{"label": "湖泊", "score": 0.7}]})
        lab.photos.save(db, "ocr", db.get(FileItem, a), {"text": "三号点位"})
        db.commit()
    people = boss.get("/gallery/people").json()["items"]
    pid = next(p["id"] for p in people if seen(boss, person_id=p["id"]) == {a})
    assert boss.patch(f"/gallery/people/{pid}", json={"name": "张三"}).status_code == 200
    assert seen(boss, q="zs") == {a} == seen(ann, q="湖泊") == seen(ann, q="三号点位") == seen(ann, q="湖边")
    assert seen(ann, q="张三") == set() and "张三" not in ann.get(f"/files/{a}").text  # 没有人物权限的，两边都找不到人
    files = lambda me, q: [x["id"] for x in me.get("/files", params={"q": q}).json()["items"]]
    assert files(ann, "湖泊") == [a] and files(ann, "张三") == []


def test_trash_and_purge(lab):
    me = lab.client(BOSS)
    a = up(me, "一.png")
    run(lab)
    with lab.site.session() as db:
        lab.photos.save(db, "faces", db.get(FileItem, a), {"faces": [face(1)]})
        db.commit()
    me.delete("/files", params={"ids": a})
    assert seen(me) == set()
    assert me.delete("/files/purge", params={"ids": a}).status_code == 204
    with lab.site.session() as db:
        assert [db.scalar(select(func.count()).select_from(m)) for m in (GalleryPhoto, GalleryFace)] == [0, 0]


def test_what_was_there_before(lab):
    me = lab.client(BOSS)
    a = up(me, "早就有的.png")
    with lab.site.session() as db:
        assert db.get(GalleryPhoto, a) is None  # 还没处理，网盘没说过
    with lab.site.session() as db:
        lab.photos.tick(db)
    assert seen(me) == {a}


def test_without_a_drive_it_says_so(tmp_path):
    with pytest.raises(KitError, match="drive"):
        Kit(testing.Site(tmp_path, {"storage"}), [PhotosPlugin()])


def test_signatures_with_a_vault():
    class Vault:
        def tag(self, what, value):
            return (what + value).encode().hex()[::-1]

    a, b = Signer(b"1"), Signer(b"2")
    assert not b.check(5, a.sign(5))
    a.vault = b.vault = Vault
    assert b.check(5, a.sign(5)) and not b.check(6, a.sign(5))


def test_one_image_model_for_both(tmp_path):
    from types import SimpleNamespace

    from eavekit_photos.local import Recognizer, scene

    r = Recognizer(tmp_path)
    same, other = SimpleNamespace(image_name=scene.DEFAULT_MODEL, _load_image=None), SimpleNamespace(image_name="别的", _load_image=None)
    assert r.share(same) is same and same._load_image and r.share(other)._load_image is None


def test_another_picture_in_its_place(lab):
    """换成另一张：旧的人名、场景和地点都不能还搜得到。"""
    me = lab.client(BOSS)
    a = up(me, "一.png")
    rt.queue.run_pending()
    with lab.site.session() as db:
        item = db.get(FileItem, a)
        item.meta = {**item.meta, "gps": [31.2, 120.1]}
        lab.photos.album.added(db, item)
        lab.photos.save(db, "scene", item, {"tags": [{"label": "湖泊", "score": 0.7}]})
        db.commit()
    place = me.get("/gallery/places").json()["items"][0]["id"]
    assert me.patch(f"/gallery/places/{place}", json={"name": "太湖"}).status_code == 200 and seen(me, q="太湖") == {a}
    out = io.BytesIO()
    Image.new("RGB", (20, 20), "red").save(out, "PNG")
    assert me.post(f"/files/{a}/versions", files={"file": ("二.png", out.getvalue())}).status_code == 201
    run(lab)
    assert seen(me, q="太湖") == seen(me, q="湖泊") == seen(me, place_id=place) == set() and seen(me) == {a}
