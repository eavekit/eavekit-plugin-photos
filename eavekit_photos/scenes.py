"""场景标签：整理标签表和识别出来的结果。只处理数据，不碰数据库和设置。"""

from typing import Any

MAX_LABELS = 200  # 标签表最多多少个
MAX_TAGS = 8  # 一张照片最多留几个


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
