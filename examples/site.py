"""只装照片识别的最小站点：看一个文件夹里的照片，页面自己写，见 site.html。没有登录，自己一个人用。

在仓库里跑起来：
  pip install vendor/*.whl && pip install --find-links vendor -e '.[dev]' uvicorn
  PHOTOS=~/Pictures uvicorn examples.site:app
然后打开 http://127.0.0.1:8000

这样就能按拍摄时间归事件、按 GPS 归地点、起名、搜索。要认人脸、场景和文字，再装
  pip install -e '.[local]'
重新启动，照片在后台一张张识别，第一次会下载模型，一共约 1 GB。识别全在本机，照片和人脸不发到外面。
下载慢时加上 HF_ENDPOINT=https://hf-mirror.com。

数据存在当前目录的 photos-data，删掉就从头来。页面从 jsdelivr 取 Vue，要能上网。
"""

import logging
import os
import tarfile
import threading
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from eavekit import Host, Kit, on_sqlite
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps
from sqlalchemy import DateTime, create_engine, event, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from eavekit_photos import Library, PhotosPlugin
from eavekit_photos.album import CN, valid_gps
from eavekit_photos.local import Recognizer

HERE = Path(__file__).resolve().parent
WEB = Path(os.environ.get("KIT_WEB", HERE.parent / "web"))
PHOTOS = Path(os.environ.get("PHOTOS", ".")).expanduser().resolve()
DATA = Path(os.environ.get("PHOTOS_DATA", "photos-data")).resolve()
DATA.mkdir(parents=True, exist_ok=True)
EXTS = {".jpg", ".jpeg", ".png", ".webp"}
log = logging.getLogger("uvicorn.error")

engine = on_sqlite(create_engine(f"sqlite:///{DATA}/photos.db", connect_args={"timeout": 30}))
event.listen(engine, "connect", lambda conn, _: conn.execute("PRAGMA journal_mode=WAL"))  # 后台识别时页面照样能看


class Base(DeclarativeBase):
    pass


class Pic(Base):
    __tablename__ = "pics"

    id: Mapped[int] = mapped_column(primary_key=True)
    path: Mapped[str] = mapped_column(unique=True)
    taken_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lat: Mapped[float | None]
    lon: Mapped[float | None]
    text: Mapped[str | None]  # 识别出来的文字，空的是还没做


class Site(Host):
    """有登录的站点在 user 和 can 里认人。"""

    capabilities = frozenset({"storage"})

    def engine(self):
        return engine

    def session(self):
        return Session(engine)

    def db(self):
        def get():
            with Session(engine) as db:
                yield db

        return Depends(get)

    def user(self, *perms: str):
        return Depends(lambda: SimpleNamespace(id=1))

    def can(self, user, perm: str) -> bool:
        return True

    def data_dir(self, plugin: str) -> Path:
        path = DATA / plugin
        path.mkdir(exist_ok=True)
        return path


class Folder(Library):
    model = Pic

    def visible(self, db, user, stmt):
        return stmt  # 自己一个人用，都看得到。有私密照片的站点在这里排除

    def show(self, item):
        return {"id": item.id, "taken_at": item.taken_at, "name": Path(item.path).name}

    def gps(self, item):
        return (item.lat, item.lon) if item.lat is not None else None

    def save_text(self, db, item, text, info):
        item.text = text


photos = PhotosPlugin(Folder())
kit = Kit(Site(), [photos])
look = Recognizer(DATA, hf_endpoint=os.environ.get("HF_ENDPOINT", ""))
stop = threading.Event()


def exif(path: Path) -> dict:
    """拍摄时间和 GPS。"""
    with Image.open(path) as im:
        tags = im.getexif()
    out: dict = {}
    try:
        when = tags.get_ifd(0x8769).get(0x9003) or tags.get(0x0132)
        out["taken_at"] = datetime.strptime(str(when), "%Y:%m:%d %H:%M:%S").replace(tzinfo=CN).astimezone(UTC)
    except ValueError:
        pass
    g = tags.get_ifd(0x8825)
    try:
        lat, lon = (sum(float(x) / 60 ** i for i, x in enumerate(g[k])) * (-1 if g[k - 1] in "SW" else 1) for k in (2, 4))
        if ok := valid_gps((lat, lon)):
            out["lat"], out["lon"] = ok
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        pass
    return out


def sync(db: Session) -> None:
    """文件夹和库对一遍：新的加进来，没了的删掉。"""
    files = {str(p.relative_to(PHOTOS)) for p in PHOTOS.rglob("*") if p.suffix.lower() in EXTS and DATA not in p.parents}
    have = {p.path: p for p in db.scalars(select(Pic))}
    for path in have.keys() - files:
        photos.album.forget(db, have[path].id)
        db.delete(have[path])
    for path in sorted(files - have.keys()):
        try:
            pic = Pic(path=path, **exif(PHOTOS / path))
        except OSError:
            continue  # 打不开的图
        db.add(pic)
        db.flush()
        photos.album.added(db, pic)
    db.commit()


def recognize_one(db: Session, kind: str, pic: Pic) -> None:
    try:
        res = look.run(kind, PHOTOS / pic.path, photos.params(kind))
    except Exception as e:  # noqa: BLE001  坏图、模型没下完都不影响别的
        log.warning("%s %s 没做成：%s", kind, pic.path, e)
        bad.add((kind, pic.id))
        return
    photos.save(db, kind, pic, res)
    db.commit()


bad: set[tuple[str, int]] = set()  # 没做成的，重启前不再试


def work() -> None:
    """后台一直转：看有没有新照片，跑定时任务，再把没识别的一张张做掉。照片多的站点换成任务队列。"""
    kinds = [k for k in ("faces", "scene", "ocr") if not (why := look.missing(k)) or log.info("%s：%s", k, why)]
    while not stop.is_set():
        with Session(engine) as db:
            sync(db)
            kit.run_tasks(db)
            for kind in kinds:
                if kind == "ocr":
                    todo = db.scalars(select(Pic).where(Pic.text.is_(None)).limit(200)).all()
                else:
                    todo = photos.todo(db, kind, 200)
                for pic in todo:
                    if stop.is_set():
                        return
                    if (kind, pic.id) not in bad:
                        recognize_one(db, kind, pic)
        stop.wait(30)


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(engine)
    kit.prepare()
    kit.start()
    stop.clear()
    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    yield
    stop.set()
    kit.stop()


app = FastAPI(lifespan=lifespan)
app.include_router(kit.router(), prefix="/api")
app.mount("/kit", StaticFiles(directory=WEB))


@app.get("/eavekit-web.js")
def framework():
    """平时由打包工具引用，这里没有打包，直接从 vendor/ 的安装包里取。"""
    with tarfile.open(next((HERE.parent / "vendor").glob("eavekit-web-*.tgz"))) as t:
        return Response(t.extractfile("package/index.js").read(), media_type="text/javascript")


@app.get("/")
def page():
    return FileResponse(HERE / "site.html")


@app.get("/thumb/{pic_id}")
def thumb(pic_id: int, db: Session = kit.host.db()):
    pic = db.get(Pic, pic_id)
    if pic is None or not (PHOTOS / pic.path).is_file():
        raise HTTPException(404)
    small = DATA / "thumbs" / f"{pic_id}.jpg"
    if not small.is_file():
        small.parent.mkdir(exist_ok=True)
        with Image.open(PHOTOS / pic.path) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((480, 480))
            im.save(small, "JPEG", quality=82)
    return Response(small.read_bytes(), media_type="image/jpeg")
