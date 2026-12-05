"""WeChat Pay (微信支付) bill adapter: xlsx export (current) and csv (older)."""

from __future__ import annotations

from bill2notion.adapters.base import Adapter
from bill2notion.models import Platform


class WechatpayAdapter(Adapter):
    platform = Platform.WECHATPAY.value
    display_name = "WeChatPay"
    email_sender = "wechatpay@tencent.com"
    file_prefix = "微信支付账单"
    columns = {
        "occurred_at": "交易时间",
        "platform_category": "交易类型",
        "counterparty": "交易对方",
        "title": "商品",
        "direction": "收/支",
        "amount": "金额(元)",
        "payment_method": "支付方式",
        "status": "当前状态",
        "transaction_id": "交易单号",
        "merchant_order_id": "商户单号",
        "remarks": "备注",
    }
