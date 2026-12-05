"""Stage 2 — parse: platform adapters that map bill rows to Transaction.

Adding a platform means writing one adapter and registering it here.
"""

from __future__ import annotations

from bill2notion.adapters.alipay import AlipayAdapter
from bill2notion.adapters.base import Adapter, AdapterOutput
from bill2notion.adapters.wechatpay import WechatpayAdapter
from bill2notion.errors import B2NError

ADAPTERS: dict[str, type[Adapter]] = {
    WechatpayAdapter.platform: WechatpayAdapter,
    AlipayAdapter.platform: AlipayAdapter,
}


def get_adapter(platform: str) -> Adapter:
    try:
        return ADAPTERS[platform]()
    except KeyError:
        raise B2NError(
            "unsupported_platform",
            f"不支持的平台：{platform}",
            f"支持：{', '.join(ADAPTERS)}",
        ) from None


__all__ = [
    "Adapter",
    "AdapterOutput",
    "AlipayAdapter",
    "WechatpayAdapter",
    "ADAPTERS",
    "get_adapter",
]
