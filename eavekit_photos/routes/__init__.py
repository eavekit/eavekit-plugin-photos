"""图集的接口：照片、人物、事件、地点，以及本人的人脸数据。

看得到哪些照片由站点的 Library.visible 决定。人物和人脸另要 gallery:people。
"""

from fastapi import APIRouter

from . import events, mine, overview, people, photos, places, related


def build_routers(plugin) -> list[APIRouter]:
    api = APIRouter(prefix="/gallery", tags=["图集"])  # i18n: 接口文档里用
    for part in (overview, photos, people, events, places, related):
        part.add(api, plugin)
    if plugin.library.accounts:
        mine.add(api, plugin)
    return [api]
