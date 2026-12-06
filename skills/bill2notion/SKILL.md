---
name: bill2notion
description: Import WeChat Pay (微信支付) and Alipay (支付宝) bill exports (.zip/.xlsx/.csv) into a Notion ledger — parse, dedupe, flag refunds and internal transfers, classify merchants. Use when the user uploads a 微信/支付宝 bill file, or asks to 记账, 导入账单 or sync their spending into Notion.
---

# Bill2Notion

`scripts/b2n.py` (in this skill's folder) does all parsing, cleaning, dedup and
writing. Run it as `python <skill-dir>/scripts/b2n.py <command>`; below it is
written `b2n`. Every command prints one JSON object; on failure it exits
non-zero with `{"error": {"code", "message", "hint"}}`. Follow the hint.

Rules:
- Never open, read or summarize the bill file yourself, and never edit the
  JSON files b2n writes. Work only from b2n's output.
- Never paste the transaction list into the chat. Report with `b2n summary`.
- The zip password is a 6-digit code from 微信支付 / 支付宝. Ask for it if the
  file is a .zip and the user has not given it. Pass it only on the command
  line and never store or repeat it.

## Steps

1. **Check.** Run `b2n doctor`. Note `mode` (`direct` or `mcp`) and
   `databases`. In mcp mode you use the Notion MCP tools; in direct mode b2n
   talks to Notion itself.

2. **Databases.** If the ledger ("Bill2Notion · 账单") or rules database
   ("Bill2Notion · 商户规则") is missing, ask the user which Notion page to put
   them under. If the user has an older Bill2Notion ledger, offer to adopt it
   instead of creating a new one.
   - direct: `b2n init --parent <page link>` or `b2n init --adopt <database link>`.
   - mcp: search Notion for those two titles first. If they are missing, run
     `b2n schema --ddl` and call `notion-create-database` once per item, with
     the given `title`, `description` and `schema`, under the user's page.
   Keep the data source ids (collection ids) of both databases.

3. **Existing rows and rules.** Direct mode skips this step.
   In mcp mode, run
   `b2n queries <file> --password <pw> --data-source-id <ledger id> --rules-data-source-id <rules id>`.
   Call `notion-query-data-sources` with each query's `arguments` unchanged and
   save each result as JSON under the query's `save_as` name. If any call
   returns exactly 100 rows, rerun `b2n queries` with `--max-rows 40`.
   If the ledger's 分类 (Category) options differ from the preset ones, pass
   them to the next step as `--categories "餐饮,交通,..."`.

4. **Parse.**
   - direct: `b2n parse <file> --password <pw> --out out/`
   - mcp: `b2n parse <file> --password <pw> --existing existing_*.json --rules rules.json --data-source-id <ledger id> --rules-data-source-id <rules id> --out out/`

   The output holds `stats`, `categories`, `unknown_merchants` and `warnings`.

5. **Classify the unknown merchants.** Skip this step if `unknown_merchants`
   is empty. For each item, decide a merchant name and a category from
   `categories`, using `counterparty` and `sample_titles`. Never invent a
   category. Write `classifications.json`; see
   [references/classification.md](references/classification.md). Then run
   `b2n apply --classifications classifications.json --out out/`.
   If apply rejects the file, fix the items it names and run it again.

6. **Write.**
   - direct: `b2n push out/`. Exit code 3 means some rows failed; run
     `b2n push out/` again to retry only those.
   - mcp: for each `out/pages_NNN.json`, call `notion-create-pages` with its
     `arguments` unchanged, one file per call, in order. Then do the same for
     each `out/rules_pages_NNN.json`. If a call fails, retry that file once,
     then tell the user which batch failed.
     See [references/mcp-mode.md](references/mcp-mode.md).

7. **Report.** Run `b2n summary out/` and tell the user:
   - new rows written and duplicates skipped
   - rows not written (closed or failed trades)
   - flagged rows: refunds, internal transfers, personal transfers
   - rows needing review
   - spend by category
   Mention the import batch id from the parse/push output, and that
   `b2n rollback --batch <id>` undoes the whole import.

## Notes

- Personal transfers (`p2p_transfer`) are never shown to you for
  classification. That is intended.
- Re-importing the same bill is safe: rows are deduplicated by `Import Key`.
- If the user says they fixed categories in Notion and wants future imports to
  follow them, run `b2n learn` (direct mode only). Show its `proposals` as a
  short list (counterparty → category) and ask which to keep. Then run
  `b2n learn --apply`, adding `--only <counterparty>` once per kept item if
  the user did not keep them all.
- Errors with code `password_required` or `bad_password`: ask the user for the
  (correct) password. `unknown_platform`: the file is not an official 微信/支付宝
  export.
