<div align="center">
  <img src="../image/BillNotionSmart.excalidraw.svg" alt="Bill2NotionLogo" style="width:12%; height:auto;" />
</div>

<p align="center"><b>把微信支付、支付寶帳單匯入 Notion：去重、清洗、分類，支援命令列、郵箱自動化與 AI agent</b></p>

<p align="center">
  <img alt="Static Badge" src="https://img.shields.io/badge/Notion-Integration-black">
  <img alt="Static Badge" src="https://img.shields.io/badge/Bill-WeChat%20Pay-1AAD19">
  <img alt="Static Badge" src="https://img.shields.io/badge/Bill-Alipay-1890FF">
  <img alt="Static Badge" src="https://img.shields.io/badge/Python-%E2%89%A53.10-green">
</p>

<p align="center">
  [<a href="../README.md">简体中文</a>] | [<a href="README_EN.md">English</a>]
</p>

> 本專案沒有使用微信支付與支付寶的官方 API（僅對商戶開放），而是處理使用者自行匯出的官方帳單檔案。
> 靈感來自**少數派**的[這篇文章](https://sspai.com/post/66658)。

## 這是什麼

Bill2Notion 把微信支付、支付寶官方匯出的帳單（`.zip` / `.xlsx` / `.csv`）匯入 Notion 記帳資料庫：

- **不重複**：每一列帶有 `Import Key`（`平台:交易單號`），同一份帳單匯入幾次都只有一份；直連模式下，交易狀態變化（例如之後退款）會更新原列。
- **時間正確**：時間以 `+08:00` 寫入，Notion 中顯示的時間與帳單一致。
- **清洗**：交易關閉的列不寫入；退款、零錢通／餘額寶等內部流轉、信用卡／花唄還款、個人轉帳、處理中的交易都會加上 `Flags` 標記，退款還會關聯到原交易。
- **分類**：先依規則（你的規則 → agent 學到的規則 → 內建常見商戶 → 支付寶交易分類）歸類，剩下的未知商戶交給 AI 判斷，判斷結果沉澱為新規則，越用越省事。
- **可回滾**：每次匯入帶有 `Import Batch`，`b2n rollback --batch <id>` 一鍵撤銷整批。
- **自動建庫**：`b2n init` 在指定頁面下建立帳單庫與商戶規則庫；舊使用者可用 `--adopt` 納管原本的資料庫。

## 三種用法

| 用法 | 適合 | 入口 |
| --- | --- | --- |
| Agent Skill | 在 Claude 等 personal agent 中上傳帳單，一句話匯入 | `skills/bill2notion/` |
| 命令列 `b2n` | 本機手動匯入、除錯 | `b2n parse` / `b2n push` / `b2n import` |
| 郵箱自動化 | 定時從郵箱取得帳單並匯入（原本的 `main.py` 流程） | `b2n fetch-email --import` / `python main.py` |

## 安裝

需要 Python ≥ 3.10。

```bash
git clone https://github.com/tsinglinrain/WeChatPay_to_Notion.git
cd WeChatPay_to_Notion

uv sync                    # 推薦：uv
uv run b2n --version

pip install -e ".[notion]" # 或者：pip
```

只想使用原本的 `python main.py`：`pip install -r requirements.txt` 後直接執行即可。

## 準備 Notion

- 建立內部整合（Internal Integration，`https://www.notion.so/profile/integrations`），把 token 寫入 `.env` 的 `NOTION_TOKEN`（將 `.env.template` 複製為 `.env`）。
- 在 Notion 中開啟一個頁面，透過右上角 `···` → **Connections** 把整合連接到該頁面。
- 建庫（二選一）：

  ```bash
  b2n init --parent <頁面連結>          # 新使用者：建立「Bill2Notion · 账单」與「Bill2Notion · 商户规则」
  b2n init --adopt <原帳單庫連結>       # 舊使用者：只新增欄位、不刪除，並為歷史列回填 Import Key
  ```

  資料庫 id 會儲存在 `~/.config/bill2notion/config.toml`，之後不必再填 `NOTION_DATA_SOURCE_ID`。
- 執行 `b2n doctor` 檢查相依套件、連線與資料庫。

## 命令列用法

```bash
b2n parse 帳單.zip --password 123456      # 解析、清洗、分類、去重，結果寫到 out/
b2n push out/                             # 寫入 Notion；中途失敗時重跑同一指令即可續傳
b2n summary out/                          # 依分類、依標記彙總
b2n import 帳單.zip --password 123456     # 一步完成 parse + push（定時任務用）
b2n rollback --batch "2026-12-06T09:30 wechatpay"
b2n learn                                 # 把你在 Notion 中改過的分類學成規則（先列清單，--apply 才寫入）
```

所有指令都會向標準輸出列印一個 JSON 物件（加上 `--human` 顯示為易讀格式）；出錯時回傳非 0 結束碼與 `{"error": {"code", "message", "hint"}}`。完整指令表請見[簡體中文說明](../README.md#命令行用法)。

### 分類

- 預設分類在 [`rules/categories.yaml`](../src/bill2notion/rules/categories.yaml)。建庫後以 Notion 中「Category」的選項為準，可直接在 Notion 中增刪改。
- 在「Bill2Notion · 商户规则」中新增一列（Pattern、Match、Field、Category，Source 選「用户」），之後相同商戶就依你的規則分類，優先順序最高。
- 也可以直接在帳單庫中修改分類，再執行 `b2n learn`：它掃描最近 90 天（可用 `--days` 調整）的帳單列，同一個交易對方若多數列是你設定的分類、而規則給不出這個結果，就列出「新增／修改規則」清單；確認後以 `b2n learn --apply` 寫入規則庫（Source 為「用户」），只寫其中幾條可用 `--only <交易對方>`。個人轉帳、退款、內部流轉等列不參與學習。
- 你在 Notion 中改過的分類與移除的 `needs_review` 會一直保留：之後交易狀態變化（例如退款）時只更新狀態、標記與關聯，不會覆蓋你的修改。
- 沒有 agent 時，命令列可接入相容 OpenAI 介面的模型（也可以是本機 Ollama）：在 `.env` 中設定 `B2N_LLM_BASE_URL`、`B2N_LLM_MODEL`、`B2N_LLM_API_KEY`。傳給模型的只有交易對方與遮蔽單號後的商品名稱，不含金額、單號、帳號，也不會傳送個人轉帳。

## 在 AI agent 中使用（Agent Skill）

`skills/bill2notion/` 是一個 Agent Skill：agent 依 `SKILL.md` 操作，以 `scripts/b2n.py` 完成所有解析與寫入，自己只負責替未知商戶分類並向你回報，不會直接讀取帳單內容。

- **Claude Code**：將 `skills/bill2notion` 複製到 `~/.claude/skills/`。
- **Claude.ai 等需要上傳的用戶端**：執行 `uv run python skills/build_skill.py`，上傳產生的 `dist/bill2notion-skill.zip`（已內含核心程式庫）。

寫入 Notion 有兩種模式，由 `b2n doctor` 自動判斷：有 `NOTION_TOKEN` 且能連線 api.notion.com 時**直連**寫入；否則為 **MCP** 模式，由腳本產生現成的 `notion-create-pages` 呼叫參數（每批最多 100 列），交給 agent 透過官方 Notion MCP 寫入。

## 郵箱自動化

在微信／支付寶中申請將帳單匯出到郵箱，再用**自己的郵箱寄給自己**解壓密碼，主旨必須是：

```text
wechatpay解压密码123456
alipay解压密码123456
```

在 `.env` 中設定 `EMAIL_USERNAME`、`EMAIL_PASSWORD`（IMAP 授權碼）、`EMAIL_IMAP_URL`，然後：

```bash
python main.py                                 # 依提示輸入 0 微信 / 1 支付寶 / 2 全部
b2n fetch-email --platform wechatpay --import   # 同上，適合定時任務
```

## 開發

```bash
uv sync
uv run pytest          # 全部離線，Notion 以 fake 實作
uv run ruff check .
```
