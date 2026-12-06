<div align="center">
  <img src="../image/BillNotionSmart.excalidraw.svg" alt="Bill2NotionLogo" style="width:12%; height:auto;" />
</div>

<p align="center"><b>Import WeChat Pay and Alipay bills into Notion: deduplicated, cleaned and classified, from the CLI, your mailbox or an AI agent</b></p>
<p align="center"><b>微信和支付宝账单发送至邮箱，邮件提取附件导入Notion</b></p>

<p align="center">
  <img alt="Static Badge" src="https://img.shields.io/badge/Notion-Integration-black">
  <img alt="Static Badge" src="https://img.shields.io/badge/WeChat%20Pay-Bill-green">
  <img alt="Static Badge" src="https://img.shields.io/badge/Alipay-Bill-blue">
  <img alt="Static Badge" src="https://img.shields.io/badge/Code_style-ruff-black">
  <img alt="Static Badge" src="https://img.shields.io/badge/Python-%E2%89%A53.10-green">
</p>

<div align="center">
  <img src="../image/Bill_to_Notion_excalidraw.svg" alt="Bill_to_Notion_excalidraw" style="width:100%; height:auto;" />
</div>

## Additional Notes

> It is recommended to find a related accounting template to achieve better results when using this tool.

> This project does not use the official APIs of WeChat Pay and Alipay. The official APIs are only available to merchants, and ordinary users currently cannot use them.
For more details, click:
[Introduction - Interface Rules | WeChat Pay Merchant Platform Documentation Center](https://pay.weixin.qq.com/wiki/doc/apiv3/wechatpay/wechatpay-1.shtml)
[Query Bill Interface - Alipay Documentation Center (alipay.com)](https://opendocs.alipay.com/open-v3/b6ddabc9_alipay.ebpp.bill.get)

> This project was inspired by [this article](https://sspai.com/post/66658) from **SSPai**. Thanks to SSPai for providing the idea.

## What it does

Bill2Notion imports official WeChat Pay and Alipay bill exports (`.zip` / `.xlsx` / `.csv`) into a Notion ledger:

- **No duplicates**: every row carries an `Import Key` (`platform:transaction id`). Importing the same bill again writes nothing new. In direct mode, a changed status (for example a later refund) updates the existing row.
- **Correct times**: times are sent with `+08:00`, so Notion shows the time printed on the bill.
- **Cleaning**: closed trades are not written. Refunds, internal transfers (零钱通 / 余额宝 ...), credit card and Huabei repayments, personal transfers and pending trades get `Flags`; refunds are linked to the original purchase.
- **Classification**: rules first (your rules → rules learned from the agent → built-in common merchants → Alipay's own category). Only the merchants left over go to an AI, and its answers become new rules, so fewer go to the AI over time.
- **Rollback**: every import has an `Import Batch`; `b2n rollback --batch <id>` undoes it.
- **Databases created for you**: `b2n init` creates the ledger and the merchant rules database under a page you choose; existing users can adopt their old database with `--adopt`.

## Three ways to use it

| Way | For | Entry point |
| --- | --- | --- |
| Agent Skill | upload a bill to Claude or another personal agent and ask it to import | `skills/bill2notion/` |
| CLI `b2n` | manual imports, debugging | `b2n parse` / `b2n push` / `b2n import` |
| Email automation | fetch bills from your mailbox on a schedule (the original `main.py` flow) | `b2n fetch-email --import` / `python main.py` |

All three use the same core library in `src/bill2notion/`.

## Install

Python ≥ 3.10 is required.

```bash
git clone https://github.com/tsinglinrain/WeChatPay_to_Notion.git
cd WeChatPay_to_Notion

# recommended: uv
uv sync
uv run b2n --version

# or pip
pip install -e ".[notion]"
b2n --version
```

To keep using `python main.py`, `pip install -r requirements.txt` is enough.

## Set up Notion

- Create an internal integration, copy its token into `NOTION_TOKEN` in `.env` (copy `.env.template` to `.env`).
  <details>
    <summary>Notion Integration</summary>
    Enter `https://www.notion.so/profile/integrations`
    <img src="../image/Notion_Integration/Notion_Integration_step1.png" alt="Notion_Integration_step1" style="width:80%; height:auto;"/>
    <img src="../image/Notion_Integration/Notion_Integration_step2.png" alt="Notion_Integration_step2" style="width:80%; height:auto;"/>
    <img src="../image/Notion_Integration/Notion_Integration_step3.png" alt="Notion_Integration_step3" style="width:80%; height:auto;"/>
    <img src="../image/Notion_Integration/Notion_Integration_step4.png" alt="Notion_Integration_step4" style="width:80%; height:auto;"/>
    <img src="../image/Notion_Integration/Notion_Integration_step5.png" alt="Notion_Integration_step5" style="width:80%; height:auto;"/>
    <img src="../image/Notion_Integration/Notion_Integration_step6.png" alt="Notion_Integration_step6" style="width:80%; height:auto;"/>
    <img src="../image/Notion_Integration/Notion_Integration_step7.png" alt="Notion_Integration_step7" style="width:80%; height:auto;"/>
    <img src="../image/Notion_Integration/Notion_Integration_step8.png" alt="Notion_Integration_step8" style="width:80%; height:auto;"/>
  </details>
- Open a Notion page and connect the integration to it (`···` → **Connections**).
- Create or adopt the databases:

  ```bash
  b2n init --parent <page link>          # new: creates "Bill2Notion · 账单" and "Bill2Notion · 商户规则"
  b2n init --adopt <old database link>   # existing users: only adds fields, never deletes; backfills Import Key
  ```

  The ids are saved to `~/.config/bill2notion/config.toml`, so `NOTION_DATA_SOURCE_ID` is no longer needed.
  You can still `duplicate` the [template](https://tsinglin.notion.site/Notion-Dashboard-2aa99f72bada807082e7ee900eae92d6) and adopt it.
- Run `b2n doctor` to check dependencies, the connection and the databases.

## CLI

```bash
b2n parse bill.zip --password 123456     # parse, clean, classify, dedupe; results in out/
b2n push out/                            # write to Notion; rerun to resume after a failure
b2n summary out/                         # totals by category and by flag

b2n import bill.zip --password 123456    # parse + push in one step (for scheduled jobs)
b2n rollback --batch "2026-12-06T09:30 wechatpay"
b2n learn                                # turn categories you fixed in Notion into rules (lists first; --apply writes)
```

Every command prints one JSON object (`--human` for a readable view). Errors exit non-zero with `{"error": {"code", "message", "hint"}}`.

| Command | Purpose |
| --- | --- |
| `b2n doctor` | check dependencies, pick direct or MCP mode, find the databases |
| `b2n init --parent <page>` / `--adopt <db>` | create or adopt the databases |
| `b2n schema --ddl` | database DDL for the Notion MCP |
| `b2n queries <file>` | MCP mode: queries needed for dedup and rules |
| `b2n parse <file>` | parse a bill; prints a summary and the unknown merchants |
| `b2n apply --classifications <file>` | validate and merge the AI's classifications |
| `b2n classify` | classify unknown merchants with a configured model (optional) |
| `b2n push <dir>` | write in direct mode |
| `b2n summary <dir>` | summary for reporting |
| `b2n rollback --batch <id>` | undo one import |
| `b2n learn [--days 90] [--apply]` | learn merchant rules from categories you fixed in Notion (direct mode) |
| `b2n import <file>` | parse + (optional) classify + push |
| `b2n fetch-email` | download bills from your mailbox; `--import` imports them |

### Categories

- The preset categories are in [`rules/categories.yaml`](../src/bill2notion/rules/categories.yaml). After the databases exist, the options of the ledger's "Category" property are the source of truth: edit them in Notion, or pass `--categories` to `b2n init`.
- Add a row to "Bill2Notion · 商户规则" (Pattern, Match, Field, Category, Source = 用户) and that merchant always gets your category.
- Or fix categories directly in the ledger and run `b2n learn`. It scans the last 90 days (`--days`). When most rows of one counterparty carry a category the rules do not give, it lists a rule to create or update. Run `b2n learn --apply` to save the list as user rules, or `--only <counterparty>` to save some of them. Personal transfers, refunds and internal moves are left out.
- Categories you set and `needs_review` flags you removed in Notion are kept: when a trade's status changes later (a refund, say), only status, flags and the refund link are updated.
- Without an agent, the CLI can use any OpenAI-compatible model, including a local Ollama: set `B2N_LLM_BASE_URL`, `B2N_LLM_MODEL` and `B2N_LLM_API_KEY` in `.env`. Only the counterparty and product names with order numbers masked are sent. Amounts, ids, accounts and personal transfers are never sent. Without a model, unknown merchants are flagged `needs_review`.

## Agent Skill

`skills/bill2notion/` is an Agent Skill. The agent follows `SKILL.md` and runs `scripts/b2n.py` for all parsing and writing. The agent itself only classifies the unknown merchants and reports back; it never reads the bill.

- **Claude Code**: copy `skills/bill2notion` to `~/.claude/skills/` (or a project's `.claude/skills/`).
- **Claude.ai and other clients that take uploads**: run `uv run python skills/build_skill.py` and upload `dist/bill2notion-skill.zip`. The zip bundles the library, so nothing is installed in the sandbox.

`b2n doctor` picks one of two write modes:

- **direct**: with `NOTION_TOKEN` and access to api.notion.com, the script writes itself.
- **MCP**: otherwise, the script prepares ready-to-send `notion-create-pages` arguments (≤ 100 rows per call), and the agent writes them through the official Notion MCP.

## Email automation

The original flow still works. Ask WeChat Pay / Alipay to email you the bill. Then send the unzip password **from your mailbox to itself**, with this exact subject:

```text
wechatpay解压密码123456
alipay解压密码123456
```

Set `EMAIL_USERNAME`, `EMAIL_PASSWORD` (IMAP app password) and `EMAIL_IMAP_URL` in `.env`. IMAP must be enabled, e.g. [163.com](https://help.mail.163.com/faqDetail.do?code=d7a5dc8471cd0c0e8b4b8f4f8e49998b374173cfe9171305fa1ce630d7f67ac2a5feb28b66796d3b). Then run:

```bash
python main.py                                 # prompts: 0 WeChat Pay / 1 Alipay / 2 both
b2n fetch-email --platform wechatpay --import   # same, for scheduled jobs
```

## Development

```bash
uv sync
uv run pytest          # fully offline; Notion is faked
uv run ruff check .
```

The JSON Schema of the parse output is in [`schema/transaction.schema.json`](../schema/transaction.schema.json).

## Roadmap

- `b2n learn`: learn rules from categories you corrected in Notion
- a scheduled GitHub Actions template
- a local stdio MCP server (`b2n mcp`)
