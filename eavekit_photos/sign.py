"""人脸小图地址的签名。<img> 带不了登录信息，所以地址里带一个短期有效的签名。"""

import hashlib
import hmac
import time
from collections.abc import Callable
from typing import Any

HOUR = 3600


class Signer:
    """按小时签，这一小时和上一小时的都认，所以有效一到两个小时。站点有自己的签名办法时继承它换掉两个函数。"""

    def __init__(self, key: bytes = b"") -> None:
        self.key = key
        self.vault: Callable[[], Any] = lambda: None  # 站点有加密存放时由插件接上，重启后旧地址还认

    def _mac(self, face_id: int, hour: int) -> str:
        if vault := self.vault():
            return vault.tag("photos.sign", f"face:{face_id}:{hour}")[:32]
        return hmac.new(self.key, f"face:{face_id}:{hour}".encode(), hashlib.sha256).hexdigest()[:24]

    def sign(self, face_id: int) -> str:
        return self._mac(face_id, int(time.time()) // HOUR)

    def check(self, face_id: int, k: str) -> bool:
        hour = int(time.time()) // HOUR
        return any(hmac.compare_digest(k.encode("utf-8", "replace"), self._mac(face_id, h).encode()) for h in (hour, hour - 1))
