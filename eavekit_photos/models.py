"""照片识别的表：照片归到事件和地点，人脸归到人物。

- 照片本身在站点自己的表里，gallery_photos 只按编号记它属于哪个事件、哪个地点、场景标签。
- 人脸算好特征后，faces.py 把同一个人的脸归到一起，名字由人来起。
- 表名沿用拆出来之前的 gallery_ 开头。照片、账号、项目的编号都不建外键。
"""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, Float, ForeignKey, Integer, LargeBinary, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

BigId = BigInteger().with_variant(Integer, "sqlite")
Json = JSON().with_variant(JSONB, "postgresql")


class Base(DeclarativeBase):
    pass


class GalleryPerson(Base):
    """一个人物 = 一组被认为是同一个人的脸。没起名字的是自动分出来的组。"""

    __tablename__ = "gallery_people"
    __table_args__ = {"sqlite_autoincrement": True}  # 编号不重用，见 GalleryFace

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64), default="", index=True)
    note: Mapped[str] = mapped_column(String(255), default="")
    # 对应的站点账号，可空
    user_id: Mapped[int | None] = mapped_column(Integer)
    # 隐藏：不在人物列表里出现，也不参与检索（路人、不想被标注的人）
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    cover_face_id: Mapped[int | None] = mapped_column(BigInteger)
    # 所有脸特征的和（float32 × 512），除以长度就是中心；增删脸时增量更新
    vec_sum: Mapped[bytes | None] = mapped_column(LargeBinary)
    face_count: Mapped[int] = mapped_column(Integer, default=0)
    photo_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), onupdate=func.now())


class GalleryFace(Base):
    __tablename__ = "gallery_faces"
    # 编号不重用：不然删掉一张脸以后，旧的头像地址能打开后来的
    __table_args__ = {"sqlite_autoincrement": True}

    id: Mapped[int] = mapped_column(BigId, primary_key=True)
    file_id: Mapped[int] = mapped_column(BigInteger, index=True)
    person_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("gallery_people.id", ondelete="SET NULL"),
                                                  index=True)
    # 框 [x1, y1, x2, y2] 和 5 个关键点，都是相对原图的比例（0–1）
    box: Mapped[list[float]] = mapped_column(Json, default=list)
    kps: Mapped[list[Any]] = mapped_column(Json, default=list)
    score: Mapped[float] = mapped_column(Float, default=0)
    size: Mapped[int] = mapped_column(Integer, default=0)  # 脸的像素大小，太小的不参与自动分组
    embedding: Mapped[bytes] = mapped_column(LargeBinary)
    # 头像小图，相对放小图的目录
    thumb: Mapped[str] = mapped_column(String(200), default="")
    # 人工指定过（归到某人或「不是这个人」）：自动分组不再动它
    manual: Mapped[bool] = mapped_column(Boolean, default=False)
    # 自动分组时和人物中心的相似度，越低越可能分错，人工复核时先看这些
    similarity: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class GalleryPlace(Base):
    """地点：按照片的 GPS 自动聚出来（半径 radius_m 内算同一处），名字由人来起。"""

    __tablename__ = "gallery_places"
    __table_args__ = {"sqlite_autoincrement": True}  # 编号不重用，见 GalleryFace

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), default="", index=True)
    lat: Mapped[float | None] = mapped_column(Float)
    lon: Mapped[float | None] = mapped_column(Float)
    radius_m: Mapped[int] = mapped_column(Integer, default=500)
    note: Mapped[str] = mapped_column(String(255), default="")
    photo_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class GalleryEvent(Base):
    """事件：按拍摄时间自动分组（相隔不超过几个小时的照片算一次活动），也可以手动建、合并、改名。"""

    __tablename__ = "gallery_events"
    __table_args__ = {"sqlite_autoincrement": True}  # 编号不重用，见 GalleryFace

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    # 标题是否自动生成（日期 + 地点 + 场景）；人改过就不再自动改
    auto_title: Mapped[bool] = mapped_column(Boolean, default=True)
    description: Mapped[str] = mapped_column(Text, default="")
    start_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    end_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    place_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("gallery_places.id", ondelete="SET NULL"))
    cover_file_id: Mapped[int | None] = mapped_column(BigInteger)
    # 站点的项目编号，按项目找照片用
    project_id: Mapped[int | None] = mapped_column(Integer, index=True)
    photo_count: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class GalleryPhoto(Base):
    """每张照片的归属。编号就是站点里照片的编号。"""

    __tablename__ = "gallery_photos"

    file_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    event_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("gallery_events.id", ondelete="SET NULL"),
                                                 index=True)
    place_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("gallery_places.id", ondelete="SET NULL"),
                                                 index=True)
    # 人手动放进 / 移出事件、改过地点：自动分组不再动它
    event_manual: Mapped[bool] = mapped_column(Boolean, default=False)
    place_manual: Mapped[bool] = mapped_column(Boolean, default=False)
    # 场景标签 [{"label": "颁奖", "score": 0.4}, ...]
    scene: Mapped[list[Any]] = mapped_column(Json, default=list)
    face_count: Mapped[int] = mapped_column(Integer, default=0)
    faces_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    scene_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GalleryOptOut(Base):
    """选择了不参与人脸识别的账号。只有照片用网盘的站点用它，自己写 Library 的记在自己那里。"""

    __tablename__ = "gallery_opt_outs"

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
