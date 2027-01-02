"""和真的网盘装在一起，照片就是网盘里的图片，站点一行代码不用写。"""

import io
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from eavekit import Kit, KitError, fit, testing
from eavekit_drive import DrivePlugin
from eavekit_drive.models import FileItem
from eavekit_drive.ports import rt
from fastapi import HTTPException
from PIL import Image
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from test_photos import face

from eavekit_photos import GalleryFace, GalleryPerson, GalleryPhoto, GalleryPlace, PhotosPlugin
from eavekit_photos.album import aware
from eavekit_photos.sign import Signer

PLAIN = "files:view files:upload files:delete gallery:view"
BOSS = f"{PLAIN} files:download files:edit files:restricted files:purge gallery:edit gallery:people"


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
    rt.queue.stop()  # 不和后台线程抢，它处理完也会登记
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


PEOPLE = f"{PLAIN} gallery:people"
NOON = datetime(2026, 7, 12, 4, tzinfo=UTC)


@pytest.fixture
def mixed(lab):
    """同一天三张：公开的一张在太湖，受限的两张在「秘密医院」。只看受限的那次事件另有一天。"""
    rt.queue.stop()
    boss, ann = lab.client(BOSS), lab.client(PLAIN, 2)
    secret = boss.post("/files/folders", json={"name": "内部", "restricted": True}).json()["id"]
    ids = [up(ann, "公开.png"), up(boss, "受限.png", "red", folder_id=secret), up(boss, "另一天.png", "blue", folder_id=secret)]
    rt.queue.run_pending()
    with lab.site.session() as db:
        for i, (fid, day, gps, scene) in enumerate(zip(ids, (0, 0, 9), ([31.2, 120.1], [39.9, 116.4], [39.9, 116.4]), ("湖泊", "手术室", "手术室"), strict=True)):
            item = db.get(FileItem, fid)
            item.taken_at, item.meta = NOON + timedelta(days=day, minutes=i), {**item.meta, "gps": gps}
            lab.photos.album.added(db, item)
            lab.photos.save(db, "faces", item, {"faces": [face(1 if i == 0 else 2, i)]})
            for _ in range(1 + 2 * (i > 0)):
                lab.photos.save(db, "scene", item, {"tags": [{"label": scene, "score": 0.7}]})
        db.commit()
        lab.photos.tick(db)
    for p, name in ((x, "秘密医院" if x["lat"] > 35 else "太湖") for x in boss.get("/gallery/places").json()["items"]):
        assert boss.patch(f"/gallery/places/{p['id']}", json={"name": name}).status_code == 200
    who = {p["id"]: seen(boss, person_id=p["id"]) for p in boss.get("/gallery/people").json()["items"]}
    for pid, photos in who.items():
        assert boss.patch(f"/gallery/people/{pid}", json={"name": "张三" if ids[0] in photos else "李四"}).status_code == 200
    lab.ids = ids
    return lab


def test_nothing_of_the_unseen_photos_shows(mixed):
    boss, ids = mixed.client(BOSS), mixed.ids
    events = {e["photo_count"]: e for e in boss.get("/gallery/events").json()["items"]}
    places = {p["name"]: p["id"] for p in boss.get("/gallery/places").json()["items"]}
    people = {p["name"]: p["id"] for p in boss.get("/gallery/people").json()["items"]}
    assert set(places) == {"太湖", "秘密医院"} and set(people) == {"张三", "李四"} and sorted(events) == [1, 2]
    for who in (mixed.client(PLAIN, 2), mixed.client(PEOPLE, 3)):
        paths = ["events", f"events/{events[2]['id']}", f"events/{events[2]['id']}/related", "places", f"places/{places['太湖']}", "summary", "photos",
                 f"photos/{ids[0]}", "people", f"people/{people['张三']}", f"people/{people['张三']}/related", f"people/{people['张三']}/similar",
                 "events?q=手术室", "events?q=秘密医院", f"events?place_id={places['秘密医院']}", "places?q=秘密", "photos?q=手术室", "photos?q=秘密医院"]
        said = {p: who.get(f"/gallery/{p}").text for p in paths}
        for path, text in said.items():
            assert not [w for w in ("秘密医院", "手术室", "李四", "39.9", "116.4", "7月21日") if w in text and w not in path], path
        for p in paths[-6:]:
            assert who.get(f"/gallery/{p}").json()["items"] == [], p
        [e] = who.get("/gallery/events").json()["items"]
        assert (e["photo_count"], e["place"], e["cover"]["id"]) == (1, "太湖", ids[0]) and "湖泊" in e["title"]
        assert who.get("/gallery/summary").json()["events"] == who.get("/gallery/summary").json()["places"] == 1
        for p in (f"events/{events[1]['id']}", f"events/{events[1]['id']}/related", f"places/{places['秘密医院']}"):
            assert who.get(f"/gallery/{p}").status_code == 404
        # 网盘自己的搜索也不会因为同一次事件带出来
        assert who.get("/files", params={"q": "手术室"}).json()["items"] == []
    assert mixed.client(PEOPLE, 3).get(f"/gallery/people/{people['李四']}").status_code == 404
    assert [p["name"] for p in mixed.client(PEOPLE, 3).get(f"/gallery/events/{events[2]['id']}").json()["people"]] == ["张三"]


def test_editing_leaves_the_unseen_alone(mixed):
    boss, ed, ids = mixed.client(BOSS), mixed.client(f"{PEOPLE} gallery:edit", 3), mixed.ids
    events = {e["photo_count"]: e["id"] for e in boss.get("/gallery/events").json()["items"]}
    place = next(p["id"] for p in boss.get("/gallery/places").json()["items"] if p["name"] == "秘密医院")
    assert ed.post(f"/gallery/events/{events[2]}/photos", json={"remove": [ids[1]]}).status_code == 200
    assert boss.get(f"/gallery/events/{events[2]}").json()["photo_count"] == 2
    assert ed.delete(f"/gallery/events/{events[2]}").status_code == 403 and ed.delete(f"/gallery/events/{events[1]}").status_code == 404
    assert ed.patch(f"/gallery/places/{place}", json={"name": "x"}).status_code == 404
    assert ed.post("/gallery/events", json={"title": "新的", "place_id": place}).status_code == 404
    assert ed.post("/gallery/events", json={"title": "新的", "place_id": 999}).status_code == 404
    assert boss.delete(f"/gallery/events/{events[2]}").status_code == 204


def test_where_it_was_taken_needs_download(mixed):
    look, load = mixed.client(PLAIN, 2), mixed.client(f"{PLAIN} files:download", 2)
    for me, shown in ((look, False), (load, True)):
        photo, place = me.get(f"/gallery/photos/{mixed.ids[0]}").json(), me.get("/gallery/places").json()["items"][0]
        assert ("gps" in photo) is shown and (place["lat"] is not None) is shown and (photo["place"]["lon"] is not None) is shown
    assert mixed.client(BOSS).patch(f"/gallery/places/{place['id']}", json={"name": ""}).status_code == 200
    assert look.get("/gallery/places").json()["items"][0]["label"] == "未命名地点" and "31.2" in load.get("/gallery/places").json()["items"][0]["label"]


def test_half_a_coordinate_does_not_block_the_drive(lab):
    rt.queue.stop()
    me = lab.client(BOSS)
    assert me.post("/gallery/places", json={"name": "半个", "lat": 31.0}).status_code == 400
    with lab.site.session() as db:  # 以前写进去的
        db.add(GalleryPlace(name="半个", lat=31.0, lon=None, radius_m=500, photo_count=0))
        db.commit()
        a = up(me, "一.png")
        item = db.get(FileItem, a)
        item.meta = {"gps": [31.0, 120.0]}
        lab.photos.album.added(db, item)
        db.commit()
    assert me.get(f"/gallery/photos/{a}").json()["place"]["lon"] == 120.0


def test_face_numbers_are_not_reused(lab):
    if lab.site.engine().dialect.name != "sqlite":
        pytest.skip("只有 SQLite 会重用编号")
    rt.queue.stop()
    me = lab.client(BOSS)
    a, b = up(me, "一.png"), up(me, "二.png", "red")
    with lab.site.session() as db:
        ids = []
        for fid in (a, b):
            lab.photos.save(db, "faces", db.get(FileItem, fid), {"faces": [face(1)]})
            ids.append(db.scalar(select(func.max(GalleryFace.id))))
            lab.photos.album.forget(db, fid)
            db.commit()
        assert ids[1] > ids[0]


def test_a_late_result_for_the_old_picture_is_refused(mixed):
    me, a = mixed.client(BOSS), mixed.ids[0]
    with mixed.site.session() as db:
        old = db.get(FileItem, a).sha256
    out = io.BytesIO()
    Image.new("RGB", (9, 9), "pink").save(out, "PNG")
    assert me.post(f"/files/{a}/versions", files={"file": ("新.png", out.getvalue())}).status_code == 201
    with mixed.site.session() as db:
        item = db.get(FileItem, a)
        assert mixed.photos.save(db, "faces", item, {"faces": [face(1)]}, old) is False
        assert mixed.photos.save(db, "faces", item, {"faces": []}, item.sha256) is True
        db.commit()
    assert "太湖" not in str(me.get(f"/gallery/photos/{a}").json())


@pytest.mark.parametrize("gone", ["trash", "purge", "remove"])
def test_what_left_takes_its_traces_along(mixed, gone):
    """受限的那张进回收站、彻底删掉、移出事件：标题、地点、时间和搜索里都不剩它的。"""
    boss, who, (a, b, _) = mixed.client(BOSS), mixed.client(PLAIN, 2), mixed.ids
    event = boss.get(f"/gallery/photos/{a}").json()["event_id"]
    if gone == "remove":
        assert boss.post(f"/gallery/events/{event}/photos", json={"remove": [b]}).status_code == 200
    else:
        boss.delete("/files", params={"ids": b})
    if gone == "purge":
        assert boss.delete("/files/purge", params={"ids": b}).status_code == 204
    run(mixed)
    for me in (who, boss):
        one = me.get(f"/gallery/events/{event}").json()
        assert (one["place"], one["photo_count"], one["cover"]["id"]) == ("太湖", 1, a) and "手术室" not in one["title"] and one["start_at"] == one["end_at"]
    for q in ("手术室", "秘密医院"):
        assert who.get("/gallery/events", params={"q": q}).json()["items"] == []


def test_only_the_unseen_one_had_a_place(mixed):
    boss, who, (a, b, _) = mixed.client(BOSS), mixed.client(PLAIN, 2), mixed.ids
    event = boss.get(f"/gallery/photos/{a}").json()["event_id"]
    boss.post("/gallery/photos/place", json={"file_ids": [a], "place_id": None})
    assert boss.get(f"/gallery/events/{event}").json()["place"] == "秘密医院" and who.get(f"/gallery/events/{event}").json()["place"] is None
    boss.delete("/files", params={"ids": b})
    assert who.get(f"/gallery/events/{event}").json()["place"] is None
    boss.delete("/files/purge", params={"ids": b})
    run(mixed)
    assert who.get(f"/gallery/events/{event}").json()["place"] is None
    mine = boss.post("/gallery/places", json={"name": "湖心岛"}).json()["id"]  # 人给事件指定的照给
    assert boss.patch(f"/gallery/events/{event}", json={"place_id": mine}).status_code == 200
    assert who.get(f"/gallery/events/{event}").json()["place"] == "湖心岛"


def test_anyone_may_stay_out(tmp_path):
    """照片用网盘，本人也能选择不参与。"""
    old = dict(vars(rt))
    try:
        with testing.lab(tmp_path, DrivePlugin(), PhotosPlugin(), capabilities={"storage", "step_up", "people"}) as lab:
            rt.queue.stop()
            boss, me = lab.client(BOSS), lab.client("", 1)
            a = up(boss, "一.png")
            photos = lab.kit.plugins[1]

            def recognize():
                with lab.site.session() as db:
                    photos.save(db, "faces", db.get(FileItem, a), {"faces": [face(1)]})
                    db.commit()
                return boss.get("/gallery/people").json()["items"][0]["id"]

            with lab.site.session() as db:
                photos.tick(db)
            pid = recognize()
            assert boss.patch(f"/gallery/people/{pid}", json={"name": "张三", "user_id": 1}).status_code == 200
            assert me.get("/gallery/me").json()["people"][0]["name"] == "张三" and lab.client().get("/gallery/me").status_code == 401
            assert me.post("/gallery/me/opt-out", json={"on": True}).json()["note"].startswith("已删除与你关联的 1 个人物")
            assert "未删除任何内容" in me.post("/gallery/me/opt-out", json={"on": True}).json()["note"]
            assert boss.get("/gallery/people").json()["items"] == [] and not list(tmp_path.rglob("photos/**/*.jpg"))
            assert boss.patch(f"/gallery/people/{recognize()}", json={"user_id": 1}).status_code == 409
            assert me.post("/gallery/me/opt-out", json={"on": False}).json()["opt_out"] is False
            assert boss.patch(f"/gallery/people/{recognize()}", json={"user_id": 1}).status_code == 200
    finally:
        vars(rt).clear()
        vars(rt).update(old)


def test_without_people_there_are_no_accounts(lab):
    assert lab.client(BOSS).get("/gallery/me").status_code == 404


def test_a_name_is_free_again_when_nothing_is_left(mixed):
    boss, a = mixed.client(BOSS), mixed.ids[0]
    people = {p["name"]: p["id"] for p in boss.get("/gallery/people").json()["items"]}
    assert boss.patch(f"/gallery/people/{people['张三']}", json={"note": "同事"}).status_code == 200
    assert boss.patch(f"/gallery/people/{people['李四']}", json={"name": "张三"}).status_code == 409
    assert mixed.client(PLAIN, 2).delete("/files", params={"ids": a}).status_code == 204  # 是 2 号传的
    assert boss.delete("/files/purge", params={"ids": a}).status_code == 204
    got = boss.patch(f"/gallery/people/{people['李四']}", json={"name": "张三"})
    assert got.status_code == 200 and got.json()["note"] == "" and got.json()["user_id"] is None  # 只让出名字


def test_linking_and_staying_out_take_turns(lab):
    """管理员正在关联，本人同时选不参与：不能变成不参与了却还对应着。"""
    if not (url := os.environ.get("EAVEKIT_TEST_DB")):
        pytest.skip("SQLite 本来就一个个写")
    rt.queue.stop()
    eng, album = fit(create_engine(url)), lab.photos.album
    with Session(eng) as db:
        db.add(GalleryPerson(id=1, name="张三"))
        db.commit()
    with Session(eng) as admin, Session(eng) as mine, ThreadPoolExecutor(1) as pool:
        assert album.link(admin, admin.get(GalleryPerson, 1), 5)
        admin.flush()
        waiting = pool.submit(lambda: (album.opt_out(mine, 5, True), mine.commit()))
        with pytest.raises(TimeoutError):
            waiting.result(0.5)
        admin.commit()
        assert waiting.result(10)[0] == 1
    with Session(eng) as db:
        assert db.get(GalleryPerson, 1) is None
        db.add(p := GalleryPerson(id=2, name="李四"))
        assert album.link(db, p, 5) is False and p.user_id is None
    eng.dispose()


def test_merging_waits_for_staying_out(lab):
    """本人正在选不参与，管理员同时把他的人物并到别人那里：账号不能跟着过去。"""
    if not (url := os.environ.get("EAVEKIT_TEST_DB")):
        pytest.skip("SQLite 本来就一个个写")
    rt.queue.stop()
    eng, album = fit(create_engine(url)), lab.photos.album
    with Session(eng) as db:
        db.add_all([GalleryPerson(id=1, name="张三", user_id=5), GalleryPerson(id=2, name="")])
        db.commit()
    with Session(eng) as mine, Session(eng) as admin, ThreadPoolExecutor(1) as pool:
        assert album.opt_out(mine, 5, True) == 1
        waiting = pool.submit(album.merge_people, admin, 1, 2)
        with pytest.raises(TimeoutError):
            waiting.result(0.5)
        mine.commit()
        with pytest.raises(HTTPException):
            waiting.result(10)
    with Session(eng) as db:
        assert [(p.id, p.user_id) for p in db.scalars(select(GalleryPerson))] == [(2, None)]
    eng.dispose()


def test_removing_a_person(mixed, tmp_path):
    boss, some, (a, b, c) = mixed.client(BOSS), mixed.client(f"{PEOPLE} gallery:edit", 3), mixed.ids
    people = {p["name"]: p["id"] for p in boss.get("/gallery/people").json()["items"]}
    zhang, li = (f"/gallery/people/{people[n]}" for n in ("张三", "李四"))
    assert mixed.client(PEOPLE, 3).delete(zhang).status_code == 403 and some.delete(li).status_code == 404
    with mixed.site.session() as db:  # 张三也在一张受限的照片里
        mixed.photos.save(db, "faces", db.get(FileItem, b), {"faces": [face(1, 5), face(2, 6)]})
        db.commit()
    assert "无权查看" in some.delete(zhang).json()["detail"]
    mixed.site.verified = False
    assert boss.delete(zhang).status_code == 428 and boss.get(zhang).status_code == 200
    mixed.site.verified = True
    thumbs = len(list(tmp_path.rglob("photos/**/*.jpg")))
    assert boss.delete(zhang).json() == {"faces": 2, "photos": 2}
    assert boss.get(zhang).status_code == 404 and len(list(tmp_path.rglob("photos/**/*.jpg"))) == thumbs - 2
    assert seen(boss) == {a, b, c} and seen(boss, q="张三") == set() and boss.get(li).status_code == 200
    assert (1, "gallery.person_delete", "张三", "删除 2 张脸的特征，涉及 2 张照片") in mixed.site.audits


def test_a_place_given_by_hand_shows_only_to_those_who_may_open_it(mixed):
    """事件的地点是人指定的，那里的照片他一张也看不到：不能从事件里看到地点名。"""
    boss, who, (a, b, c) = mixed.client(BOSS), mixed.client(PLAIN, 2), mixed.ids
    places = {p["name"]: p["id"] for p in boss.get("/gallery/places").json()["items"]}
    event = boss.get(f"/gallery/photos/{a}").json()["event_id"]
    boss.post(f"/gallery/events/{event}/photos", json={"remove": [b]})  # 秘密医院只剩另一天那张
    assert boss.patch(f"/gallery/events/{event}", json={"place_id": places["秘密医院"]}).json()["place"] == "秘密医院"
    assert who.get(f"/gallery/places/{places['秘密医院']}").status_code == 404
    for path in (f"events/{event}", "events", "events?q=秘密医院", f"events?place_id={places['秘密医院']}", f"photos/{a}", f"places/{places['太湖']}"):
        assert "秘密医院" not in who.get(f"/gallery/{path}").text, path
    one = who.get(f"/gallery/events/{event}").json()
    assert (one["place"], one["place_id"]) == ("太湖", places["太湖"]) and "太湖" in one["title"]  # 换成看得到的照片里的
    boss.delete("/files", params={"ids": c})  # 进了回收站也一样
    assert "秘密医院" not in who.get("/gallery/events").text


def test_the_unseen_do_not_change_the_order(lab):
    """两次事件里他看得到的一早一晚，看不到的反过来：先后只按看得到的排。"""
    rt.queue.stop()
    boss, who = lab.client(BOSS), lab.client(PEOPLE, 2)
    secret = boss.post("/files/folders", json={"name": "内部", "restricted": True}).json()["id"]
    early, late = up(boss, "早.png"), up(boss, "晚.png", "red")
    hidden = up(boss, "看不到.png", "blue", folder_id=secret)
    with lab.site.session() as db:
        place = GalleryPlace(name="太湖", radius_m=500, photo_count=0)
        db.add(place)
        db.flush()
        for fid, day in ((early, 0), (late, 5), (hidden, -9)):
            item = db.get(FileItem, fid)
            item.taken_at = NOON + timedelta(days=day)
            lab.photos.album.added(db, item)
            lab.photos.album.row(db, fid).place_id = place.id
            lab.photos.save(db, "faces", item, {"faces": [face(1, fid)]})
        db.commit()
        at, pid = place.id, db.scalar(select(GalleryPerson.id))
    first = boss.post("/gallery/events", json={"title": "早", "file_ids": [early]}).json()["id"]
    second = boss.post("/gallery/events", json={"title": "晚", "file_ids": [late, hidden]}).json()["id"]
    lists = {"/gallery/events": "items", "/gallery/events?q=早 ": "items", f"/gallery/places/{at}": "events", f"/gallery/people/{pid}/related": "events"}
    said = {url: [e["id"] for e in who.get(url).json()[key]] for url, key in lists.items()}
    assert said == {**dict.fromkeys(lists, [second, first]), "/gallery/events?q=早 ": [first]}
    assert [e["id"] for e in boss.get("/gallery/events").json()["items"]] == [first, second]
    assert [e["id"] for p in (1, 2) for e in who.get("/gallery/events", params={"page": p, "page_size": 1}).json()["items"]] == [second, first]


def test_what_the_site_gets_about_an_event_is_what_he_sees(mixed, monkeypatch):
    """站点按事件的时间和地点找材料，不能拿到看不到的照片带来的。"""
    boss, who, (a, *_) = mixed.client(BOSS), mixed.client(PLAIN, 2), mixed.ids
    event, got = boss.get(f"/gallery/photos/{a}").json()["event_id"], []
    monkeypatch.setattr(type(mixed.photos.library), "event_more", lambda self, db, user, e, names, days: got.append((e.id, e.title, e.start_at, e.end_at, e.place_id)) or {})
    assert who.get(f"/gallery/events/{event}/related").status_code == 200
    shown = who.get(f"/gallery/events/{event}").json()
    assert (got[0][0], got[0][1], got[0][4]) == (event, shown["title"], shown["place_id"]) and aware(got[0][2]) == aware(got[0][3]) == NOON


def test_a_name_known_only_from_the_unseen(mixed):
    """看不到李四的人给脸起名叫李四：不能归到那个人名下，也不能从报错里试出有没有这个人。"""
    boss, ed, (a, *_) = mixed.client(BOSS), mixed.client(f"{PEOPLE} gallery:edit", 3), mixed.ids
    people = {p["name"]: p["id"] for p in boss.get("/gallery/people").json()["items"]}
    assert boss.patch(f"/gallery/people/{people['李四']}", json={"note": "病人"}).status_code == 200
    one = boss.get(f"/gallery/photos/{a}").json()["faces"][0]["id"]
    got = ed.post(f"/gallery/faces/{one}", json={"new_name": "李四"})
    assert got.status_code == 200 and got.json()["person_id"] != people["李四"] and "病人" not in ed.get("/gallery/people").text
    assert ed.patch(f"/gallery/people/{got.json()['person_id']}", json={"name": "王五"}).status_code == 200
    assert ed.patch(f"/gallery/people/{got.json()['person_id']}", json={"name": "李四"}).status_code == 200
    assert boss.get(f"/gallery/people/{people['李四']}").json()["note"] == "病人"
    assert boss.post(f"/gallery/faces/{one}", json={"new_name": "李四"}).json()["person_id"] in {p["id"] for p in boss.get("/gallery/people", params={"q": "李四"}).json()["items"]}


def test_face_numbers_go_with_the_person(mixed):
    """删掉人物：照片上的张数按剩下的脸算，另一个人的还在。"""
    boss, (a, b, c) = mixed.client(BOSS), mixed.ids
    with mixed.site.session() as db:
        mixed.photos.save(db, "faces", db.get(FileItem, b), {"faces": [face(1, 5), face(2, 6)]})
        db.commit()
    count = lambda: [boss.get(f"/gallery/photos/{i}").json()["face_count"] for i in (a, b, c)]
    assert count() == [1, 2, 1]
    zhang = next(p["id"] for p in boss.get("/gallery/people").json()["items"] if p["name"] == "张三")
    assert boss.delete(f"/gallery/people/{zhang}").status_code == 200
    assert count() == [0, 1, 1]


def test_old_face_numbers_are_put_right(mixed):
    """以前删过人物的，升级时按还在的脸重数一遍。"""
    with mixed.site.session() as db:
        for i, n in zip(mixed.ids, (4, 0, 1), strict=True):
            db.get(GalleryPhoto, i).face_count = n
        db.commit()
        [step] = [m for m in mixed.photos.migrations if m.key == "face_count"]
        for _ in range(2):
            step.run(db)
            db.commit()
        assert [db.scalar(select(GalleryPhoto.face_count).where(GalleryPhoto.file_id == i)) for i in mixed.ids] == [1, 1, 1]


def test_in_english(lab):
    """标签和标题存的是中文，英文的人看到英文，两种都搜得到；站点自己写的标签原样显示。"""
    lab.site.languages = ("zh-CN", "en")
    zh, en = lab.client(BOSS), lab.client(BOSS, **{"Accept-Language": "en"})
    a, b = up(zh, "a.png"), up(zh, "b.png", "red")
    rt.queue.run_pending()
    with lab.site.session() as db:
        for i, day, tag in ((a, 0, "湖泊"), (b, 40, "机房")):
            item = db.get(FileItem, i)
            item.taken_at, item.meta = NOON + timedelta(days=day), {**item.meta, "gps": [31.2, 120.1]}
            lab.photos.album.added(db, item)
            lab.photos.save(db, "scene", item, {"tags": [{"label": tag, "score": 0.7}]})
        lab.photos.tick(db)
    month = f"{NOON:%b}"
    titles = [e["title"] for e in en.get("/gallery/events").json()["items"]]
    assert titles[1].startswith(f"{month} ") and titles[1].endswith(f", {NOON.year} · Lake") and titles[0].endswith(" · 机房")
    assert zh.get("/gallery/events").json()["items"][1]["title"].endswith("日 · 湖泊")
    assert [len(en.get("/gallery/events", params={"q": q}).json()["items"]) for q in ("lake", "湖泊", "没有的")] == [1, 1, 0]
    assert seen(en, q="lake") == seen(zh, q="湖泊") == seen(zh, q="LAKE") == {a}
    assert en.get(f"/gallery/photos/{a}").json()["scene"][0]["label"] == "Lake" and zh.get(f"/gallery/photos/{a}").json()["scene"][0]["label"] == "湖泊"
    assert en.get("/gallery/places").json()["items"][0]["label"] == "Unnamed place (31.200, 120.100)"
    assert en.get("/gallery/events/999").json()["detail"] == "Couldn't find this event"
    assert zh.get("/gallery/events/999").json()["detail"] == "事件不存在"


def test_built_in_labels_have_names():
    from eavekit_photos import scenes
    from eavekit_photos.local.scene import DEFAULT_LABELS

    assert list(scenes.BUILT_IN) == DEFAULT_LABELS
    assert all(x.to("en").isascii() for x in scenes.BUILT_IN.values())
