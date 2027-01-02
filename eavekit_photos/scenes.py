"""场景标签：整理标签表和识别出来的结果。只处理数据，不碰数据库和设置。"""

from typing import Any

from .text import T

MAX_LABELS = 200  # 标签表最多多少个
MAX_TAGS = 8  # 一张照片最多留几个


# 内置的一组场景标签，和 local/scene.py 的一样。存的是中文，显示时换语言；站点自己写的原样显示
BUILT_IN = {str(x): x for x in (
    T("scene.group"), T("scene.award"), T("scene.contest"), T("scene.defense"), T("scene.meeting"),
    T("scene.lecture"), T("scene.lab"), T("scene.experiment"), T("scene.sampling"), T("scene.river"),
    T("scene.lake"), T("scene.water"), T("scene.boat"), T("scene.drone"), T("scene.circuit"),
    T("scene.screen"), T("scene.poster"), T("scene.certificate"), T("scene.document"), T("scene.booth"),
    T("scene.outdoor"), T("scene.indoor"), T("scene.night"))}


def named(label: str) -> str:
    return BUILT_IN.get(label, label)


def parse_labels(raw: str) -> list[str]:
    """设置里逗号隔开的标签表，中英文逗号都认。"""
    return [x.strip() for x in raw.replace("，", ",").split(",") if x.strip()][:MAX_LABELS]


def clean_tags(tags: Any) -> list[dict[str, Any]]:
    out = []
    for t in (tags or [])[:MAX_TAGS]:
        try:
            out.append({"label": str(t["label"])[:20], "score": round(float(t.get("score", 0)), 3)})
        except (KeyError, TypeError, ValueError):
            continue
    return out
