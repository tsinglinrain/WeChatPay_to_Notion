# classifications.json

One item per entry of `unknown_merchants` (match on `counterparty` exactly as
b2n printed it):

```json
[
  {
    "counterparty": "杭州某某餐饮管理有限公司",
    "merchant": "某某面馆",
    "category": "餐饮",
    "confidence": 0.9,
    "save_rule": true,
    "rule": {"field": "交易对方", "match": "精确", "pattern": "杭州某某餐饮管理有限公司"}
  }
]
```

| key | meaning |
| --- | --- |
| `counterparty` | required; copied from `unknown_merchants` |
| `merchant` | short, human name of the shop or brand (optional) |
| `category` | one of the `categories` from the parse output, or `null` if unsure |
| `confidence` | 0–1. Below 0.7 the rows get no category and are flagged `needs_review` |
| `save_rule` | `true` to remember this merchant as a rule (only used when confidence ≥ 0.7) |
| `rule` | optional; defaults to an exact match on 交易对方. `match`: 精确 / 包含 / 正则; `field`: 交易对方 / 商品说明 |

How to decide:
- Use the company name, the brand inside it, and `sample_titles` (order numbers
  are masked). A 餐饮管理 / 餐饮服务 company is 餐饮; a 便利店 / 超市 is 日用; and so on.
- Respect `direction`. Expense rows take expense categories, income rows
  income categories. b2n rejects a mismatch.
- If you cannot tell, use `"category": null` or a low confidence. Do not
  guess. The user reviews `needs_review` rows in Notion.
- Use `save_rule: true` only for merchants that will recur, such as shops,
  apps and utilities, not one-off payees.
- Prefer `包含` rules on a stable brand name (for example `"pattern": "某某面馆"`)
  when the legal company name varies between branches.

If `b2n apply` returns `invalid_classifications`, its message lists every
problem. Fix those items and run apply again; each run starts from the parse
output, so repeating it is safe.
