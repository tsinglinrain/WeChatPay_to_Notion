"""Build synthetic, fully desensitised bill files for tests.

The layout mirrors the real exports (preamble, separator line, header row,
WeChat xlsx with native datetime/number cells, Alipay GBK csv with tab-padded
order numbers). Run this file to regenerate the committed fixtures:

    uv run python tests/builders.py
"""

from __future__ import annotations

import csv
import io
from datetime import datetime
from pathlib import Path

WECHAT_HEADER = [
    "交易时间",
    "交易类型",
    "交易对方",
    "商品",
    "收/支",
    "金额(元)",
    "支付方式",
    "当前状态",
    "交易单号",
    "商户单号",
    "备注",
]
ALIPAY_HEADER = [
    "交易时间",
    "交易分类",
    "交易对方",
    "对方账号",
    "商品说明",
    "收/支",
    "金额",
    "收/付款方式",
    "交易状态",
    "交易订单号",
    "商家订单号",
    "备注",
    "",
]

# (time, type, counterparty, title, direction, amount, method, status, tx id, merchant id, remark, expected flag)
WECHAT_CASES = [
    (
        "2026-11-05 08:08:50",
        "扫二维码付款",
        "早餐摊",
        "收款方备注:二维码收款",
        "支出",
        5,
        "零钱",
        "已转账",
        "53110000000000000001",
        "10001073000000000001",
        "/",
        None,
    ),
    (
        "2026-11-06 12:00:00",
        "商户消费",
        "肯德基",
        "KFC_PREWX0000000002",
        "支出",
        25.9,
        "零钱",
        "支付成功",
        "42000000000000000002",
        "KFC00000000000000002",
        "/",
        None,
    ),
    (
        "2026-11-07 19:30:00",
        "商户消费",
        "美团平台商户",
        "某面馆 - 大众点评智能点餐",
        "支出",
        38,
        "零钱通",
        "已全额退款",
        "42000000000000000003",
        "M0000000000000000003",
        "/",
        "refunded",
    ),
    (
        "2026-11-07 20:10:00",
        "商户消费-退款",
        "美团平台商户",
        "退款-某面馆",
        "收入",
        38,
        "零钱通",
        "已全额退款",
        "50300000000000000004",
        "M0000000000000000003",
        "/",
        "refund",
    ),
    (
        "2026-11-11 12:15:08",
        "转入零钱通-来自某银行(0000)",
        "/",
        "/",
        "/",
        1000,
        "某银行储蓄卡(0000)",
        "支付成功",
        "45000000000000000005",
        "18000000000000000005",
        "/",
        "internal_transfer",
    ),
    (
        "2026-11-12 09:00:00",
        "零钱提现",
        "某银行(0000)",
        "/",
        "/",
        200,
        "零钱",
        "提现已到账",
        "10000000000000000006",
        "/",
        "/",
        "internal_transfer",
    ),
    (
        "2026-11-13 10:00:00",
        "信用卡还款",
        "某银行信用卡",
        "信用卡还款",
        "/",
        500,
        "零钱通",
        "还款成功",
        "10000000000000000007",
        "/",
        "/",
        "credit_repayment",
    ),
    (
        "2026-11-23 12:02:06",
        "转账",
        "张三 (zhangsan)",
        "转账备注:微信转账",
        "收入",
        15.7,
        "/",
        "已存入零钱",
        "10000500000000000008",
        "/",
        "/",
        "p2p_transfer",
    ),
    (
        "2026-11-26 09:31:41",
        "微信红包",
        "李四",
        "/",
        "支出",
        66,
        "零钱",
        "支付成功",
        "10000398000000000009",
        "10000398000000000009",
        "/",
        "p2p_transfer",
    ),
    (
        "2026-11-27 13:00:00",
        "商户消费",
        "某超市",
        "收银台1",
        "支出",
        12.5,
        "零钱",
        "已关闭",
        "42000000000000000010",
        "S0000000000000000010",
        "/",
        "closed",
    ),
    (
        "2026-11-28 18:00:00",
        "商户消费",
        "某某餐饮管理有限公司",
        "点餐即支付",
        "支出",
        46,
        "零钱通",
        "支付成功",
        "42000000000000000011",
        "C0000000000000000011",
        "/",
        None,
    ),
    (
        "2026-11-29 08:00:00",
        "商户消费",
        "中国移动",
        "话费充值",
        "支出",
        50,
        "零钱通",
        "支付成功",
        "42000000000000000012",
        "Y0000000000000000012",
        "/",
        None,
    ),
    (
        "2026-12-01 21:00:00",
        "商户消费",
        "杭州某某贸易有限公司",
        "某商品",
        "支出",
        88.8,
        "零钱",
        "支付成功",
        "42000000000000000013",
        "H0000000000000000013",
        "/",
        None,
    ),
]

ALIPAY_CASES = [
    (
        "2024-08-22 08:19:51",
        "日用百货",
        "公寓",
        "wei***@163.com",
        "379379",
        "支出",
        "6.90",
        "余额宝",
        "交易成功",
        "20240820000000000001",
        "0379000000000000001",
        "",
        None,
    ),
    (
        "2024-08-18 15:38:32",
        "交通出行",
        "某市地铁运营有限公司",
        "cst***@163.com",
        "地铁-乘车(甲站-乙站)",
        "支出",
        "3.00",
        "余额宝",
        "交易成功",
        "20240818000000000002",
        "31080000000000002",
        "",
        None,
    ),
    (
        "2024-08-18 11:00:00",
        "餐饮美食",
        "某某小吃店",
        "/",
        "外卖订单",
        "支出",
        "30.00",
        "余额宝",
        "交易关闭",
        "20240818000000000003",
        "W0000000000000003",
        "",
        "closed",
    ),
    (
        "2024-08-19 20:15:56",
        "家居家装",
        "稻草**店",
        "doc***@yeah.net",
        "收纳盒",
        "支出",
        "19.80",
        "余额宝",
        "交易成功",
        "20240819000000000004",
        "T200P0000000000004",
        "",
        "refunded",
    ),
    (
        "2024-08-20 10:00:00",
        "退款",
        "稻草**店",
        "doc***@yeah.net",
        "退款-收纳盒",
        "不计收支",
        "19.80",
        "余额宝",
        "退款成功",
        "20240819000000000004_R1",
        "T200P0000000000004",
        "",
        "refund",
    ),
    (
        "2024-08-20 00:30:00",
        "投资理财",
        "余额宝",
        "/",
        "余额宝-自动转入",
        "不计收支",
        "100.00",
        "账户余额",
        "交易成功",
        "20240820000000000006",
        "",
        "",
        "internal_transfer",
    ),
    (
        "2024-08-21 09:00:00",
        "信用借还",
        "花呗",
        "/",
        "花呗主动还款-2024年08月账单",
        "不计收支",
        "300.00",
        "余额宝",
        "还款成功",
        "20240821000000000007",
        "",
        "",
        "credit_repayment",
    ),
    (
        "2024-08-19 21:11:56",
        "转账红包",
        "王五(***)",
        "165******68",
        "转账",
        "支出",
        "722.00",
        "某银行储蓄卡(0000)",
        "交易成功",
        "20240819000000000008",
        "",
        "",
        "p2p_transfer",
    ),
    (
        "2024-08-19 20:20:00",
        "家居家装",
        "某杂货店",
        "doc***@yeah.net",
        "桌面收纳筐",
        "支出",
        "15.00",
        "余额宝",
        "等待确认收货",
        "20240819000000000009",
        "T200P0000000000009",
        "",
        "pending",
    ),
    (
        "2024-08-18 18:52:58",
        "文化休闲",
        "哔哩哔哩会员购",
        "don***@bilibili.com",
        "bilibili票务",
        "支出",
        "69.00",
        "余额宝",
        "交易成功",
        "20240818000000000010",
        "48020000000000010",
        "",
        None,
    ),
    (
        "2024-08-17 12:00:00",
        "其他",
        "某某工作室",
        "/",
        "服务费",
        "支出",
        "45.00",
        "余额宝",
        "交易成功",
        "20240817000000000011",
        "Q0000000000000011",
        "",
        None,
    ),
]


def wechat_rows(cases=WECHAT_CASES) -> list[list]:
    rows: list[list] = [
        ["微信支付账单明细"],
        ["微信昵称：[测试用户]"],
        ["起始时间：[2026-11-05 00:00:00] 终止时间：[2026-12-05 15:50:46]"],
        ["导出类型：[全部账单]"],
        ["导出时间：[2026-12-05 15:50:46]"],
        [],
        [f"共{len(cases)}笔记录"],
        ["收入：0笔 0.00元"],
        ["支出：0笔 0.00元"],
        ["中性交易：0笔 0.00元"],
        ["注："],
        ["1. 充值/提现/理财通购买/零钱通存取/信用卡还款等交易，将计入中性交易"],
        ["4. 本账单中所有时间均为UTC+08:00时间"],
        [],
        ["----------------------微信支付账单明细列表--------------------"],
        WECHAT_HEADER,
    ]
    for case in cases:
        rows.append(list(case[:11]))
    return rows


def write_wechat_xlsx(path: Path, cases=WECHAT_CASES) -> Path:
    import openpyxl

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Sheet1"
    for row in wechat_rows(cases):
        converted = list(row)
        if row and row is not WECHAT_HEADER and len(row) == 11 and row[0][:2] == "20":
            converted[0] = datetime.strptime(row[0], "%Y-%m-%d %H:%M:%S")
        sheet.append(converted)
    workbook.save(path)
    return path


def wechat_csv_text(cases=WECHAT_CASES) -> str:
    """The older WeChat csv export: ¥ amounts and tab-padded order numbers."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    for row in wechat_rows(cases):
        if len(row) == 11 and row is not WECHAT_HEADER:
            row = list(row)
            row[5] = f"¥{row[5]:.2f}" if isinstance(row[5], (int, float)) else row[5]
            row[8] = f"{row[8]}\t"
            row[9] = f"{row[9]}\t"
        writer.writerow(row)
    return buf.getvalue()


def alipay_csv_text(cases=ALIPAY_CASES) -> str:
    lines = [
        "------------------------------------------------------------------------------------",
        "导出信息：",
        "姓名：测试用户",
        "支付宝账户：157*******1",
        "起始时间：[2024-08-13 00:00:00]    终止时间：[2024-08-22 23:59:59]",
        "导出交易类型：[全部]",
        "导出时间：[2024-08-22 13:56:25]",
        f"共{len(cases)}笔记录",
        "",
        "特别提示：",
        "8.本明细仅展示当前账单中的交易，不包括已删除的记录；",
        "",
        "------------------------支付宝（中国）网络技术有限公司  电子客户回单------------------------",
        ",".join(ALIPAY_HEADER),
    ]
    for case in cases:
        cells = list(case[:12])
        cells[9] = f"{cells[9]}\t"
        cells[10] = f"{cells[10]}\t"
        lines.append(",".join(cells) + ",")
    return "\r\n".join(lines) + "\r\n"


def write_alipay_csv(path: Path, cases=ALIPAY_CASES) -> Path:
    path.write_bytes(alipay_csv_text(cases).encode("gbk"))
    return path


def write_wechat_csv(path: Path, cases=WECHAT_CASES) -> Path:
    path.write_bytes(wechat_csv_text(cases).encode("utf-8-sig"))
    return path


def write_encrypted_zip(path: Path, members: dict[str, bytes], password: str) -> Path:
    import pyzipper

    with pyzipper.AESZipFile(
        path, "w", compression=pyzipper.ZIP_DEFLATED, encryption=pyzipper.WZ_AES
    ) as archive:
        archive.setpassword(password.encode())
        for name, data in members.items():
            archive.writestr(name, data)
    return path


def wechat_expected_flags() -> dict[str, str | None]:
    """transaction id -> the cleaning flag each WeChat case is designed to trigger."""
    return {case[8]: case[11] for case in WECHAT_CASES}


def alipay_expected_flags() -> dict[str, str | None]:
    return {case[9]: case[12] for case in ALIPAY_CASES}


if __name__ == "__main__":
    out = Path(__file__).parent / "fixtures"
    write_wechat_xlsx(out / "wechat_cases.xlsx")
    write_wechat_csv(out / "wechat_cases.csv")
    write_alipay_csv(out / "alipay_cases.csv")
    print("fixtures written to", out)
