"""Alipay (支付宝) bill adapter: GBK-encoded csv export."""

from __future__ import annotations

from bill2notion.adapters.base import Adapter
from bill2notion.models import Platform


class AlipayAdapter(Adapter):
    platform = Platform.ALIPAY.value
    display_name = "Alipay"
    email_sender = "service@mail.alipay.com"
    file_prefix = "支付宝交易明细"
    columns = {
        "occurred_at": "交易时间",
        "platform_category": "交易分类",
        "counterparty": "交易对方",
        "title": "商品说明",
        "direction": "收/支",
        "amount": "金额",
        "payment_method": "收/付款方式",
        "status": "交易状态",
        "transaction_id": "交易订单号",
        "merchant_order_id": "商家订单号",
        "remarks": "备注",
    }
