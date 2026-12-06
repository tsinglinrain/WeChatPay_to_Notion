<div align="center">
  <img src="https://socialify.git.ci/tsinglinrain/WeChatPay_to_Notion/image?custom_description=WeChat+and+Alipay+bills+are+sent+to+emails%2C+and+email+attachments+are+extracted+and+imported+into+Notion.%0A%E5%BE%AE%E4%BF%A1%E5%92%8C%E6%94%AF%E4%BB%98%E5%AE%9D%E8%B4%A6%E5%8D%95%E5%8F%91%E9%80%81%E8%87%B3%E9%82%AE%E7%AE%B1%EF%BC%8C%E9%82%AE%E4%BB%B6%E6%8F%90%E5%8F%96%E9%99%84%E4%BB%B6%E5%AF%BC%E5%85%A5Notion&description=1&font=Jost&language=1&logo=https%3A%2F%2Fgithub.com%2Ftsinglinrain%2FWeChatPay_to_Notion%2Fraw%2Fmain%2Fimage%2Flogo%2FBill2notion24.svg&name=1&owner=1&pattern=Brick+Wall&theme=Light" alt="WeChatPay_to_Notion" width="640" height="320" />
</div>

<p align="center">
  <img alt="Static Badge" src="https://img.shields.io/badge/Notion-Integration-black">
  <img alt="Static Badge" src="https://img.shields.io/badge/Bill-WeChat%20Pay-1AAD19">
  <img alt="Static Badge" src="https://img.shields.io/badge/Bill-Alipay-1890FF">
  <a href="https://github.com/astral-sh/ruff"><img alt="Static Badge" src="https://img.shields.io/badge/code_style-ruff-black"></a>
  <img alt="Static Badge" src="https://img.shields.io/badge/Python-%E2%89%A53.10-green">
  <a href="https://github.com/ramnes/notion-sdk-py"><img alt="Static Badge" src="https://img.shields.io/badge/notion--sdk--py-notion--client-blue"></a>
</p>

<p align="center">
  [<a href="docs/README_EN.md">English</a>] | [<a href="docs/README_zh_Hant.md">中文(繁體)</a>]
</p>

<div align="center">
  <img src="./image/banner/preview.gif" alt="Bill2Notion_zh_cn" style="width:100%; height:auto;" />
</div>

<div align="center">
  <img src="./image/banner/Bill2Notion_Workflow_zh_cn.svg" alt="Bill2Notion_Workflow_zh_cn" style="width:100%; height:auto;" />
</div>

<details>
  <summary>导入效果静态图</summary>
    <div align="center">
      <img src="./image/banner/visualization_static.png" alt="visualization_static" style="width:100%; height:auto;" />
</div>
</details>

## 其他说明

> 寻找相关记账的模板，配合使用效果更佳哦。

> 没有使用WeChat Pay以及Alipay的官方API）微信支付和支付宝官方API仅仅对商户开放使用，普通人目前无法使用。<br>
详情点击:<br>
    [简介-接口规则 | 微信支付商户平台文档中心](https://pay.weixin.qq.com/wiki/doc/apiv3/wechatpay/wechatpay-1.shtml) <br>
    [查询账单接口 - 支付宝文档中心 (alipay.com)](https://opendocs.alipay.com/open-v3/b6ddabc9_alipay.ebpp.bill.get)

> 灵感来源于**少数派**的[这篇文章](https://sspai.com/post/66658)，感谢少数派提供的思路。


## 这是什么

Bill2Notion 把微信支付、支付宝官方导出的账单（`.zip` / `.xlsx` / `.csv`）导入 Notion 记账数据库：

- **不重复**：每行带 `Import Key`（`平台:交易单号`），同一份账单导入多少次都只有一份；直连模式下，交易状态变化（例如后来退款）会更新原行。
- **时间正确**：时间按 `+08:00` 写入，Notion 里显示的时间与账单一致。
- **清洗**：交易关闭的行不写入；退款、零钱通/余额宝等内部流转、信用卡/花呗还款、个人转账、处理中的交易都会打上 `Flags` 标记，退款还会关联到原交易。
- **分类**：先按规则（你的规则 → agent 学到的规则 → 内置常见商户 → 支付宝交易分类）归类，剩下的未知商户交给 AI 判断，判断结果沉淀为新规则，越用越省事。
- **可回滚**：每次导入带 `Import Batch`，`b2n rollback --batch <id>` 一键撤销整批。
- **自动建库**：`b2n init` 在你指定的页面下建好账单库和商户规则库；老用户可以用 `--adopt` 纳管原来的数据库。

## 三种用法

| 用法 | 适合 | 入口 |
| --- | --- | --- |
| Agent Skill | 在 Claude 等 personal agent 里上传账单，一句话导入 | `skills/bill2notion/` |
| 命令行 `b2n` | 本地手动导入、调试 | `b2n parse` / `b2n push` / `b2n import` |
| 邮箱自动化 | 定时从邮箱拉取账单并导入（原来的 `main.py` 流程） | `b2n fetch-email --import` / `python main.py` |

三种用法共用同一个核心库 `src/bill2notion/`。

## 安装

需要 Python ≥ 3.10。

```bash
git clone https://github.com/tsinglinrain/WeChatPay_to_Notion.git
cd WeChatPay_to_Notion

# 推荐：uv
uv sync                    # 创建虚拟环境并安装依赖
uv run b2n --version

# 或者：pip
pip install -e ".[notion]"
b2n --version
```

只想用原来的 `python main.py` 也可以：`pip install -r requirements.txt` 后直接运行。

## 准备 Notion

- 创建内部集成（Internal Integration），拿到 token，写进 `.env` 的 `NOTION_TOKEN`（复制 `.env.template` 为 `.env`）。
  
  <details>
    <summary>Notion Integration 图示</summary>

    可以参考官方文档[Internal integration auth flow set-up](https://developers.notion.com/docs/authorization)

    键入`https://www.notion.so/profile/integrations`

    <img src="./image/Notion_Integration/Notion_Integration_step1.png" alt="Notion_Integration_step1" style="width:80%; height:auto;"/>
    <img src="./image/Notion_Integration/Notion_Integration_step2.png" alt="Notion_Integration_step2" style="width:80%; height:auto;"/>
    <img src="./image/Notion_Integration/Notion_Integration_step3.png" alt="Notion_Integration_step3" style="width:80%; height:auto;"/>
    <img src="./image/Notion_Integration/Notion_Integration_step4.png" alt="Notion_Integration_step4" style="width:80%; height:auto;"/>
    <img src="./image/Notion_Integration/Notion_Integration_step5.png" alt="Notion_Integration_step5" style="width:80%; height:auto;"/>
    <img src="./image/Notion_Integration/Notion_Integration_step6.png" alt="Notion_Integration_step6" style="width:80%; height:auto;"/>
    <img src="./image/Notion_Integration/Notion_Integration_step7.png" alt="Notion_Integration_step7" style="width:80%; height:auto;"/>
    <img src="./image/Notion_Integration/Notion_Integration_step8.png" alt="Notion_Integration_step8" style="width:80%; height:auto;"/>
  </details>

- 在 Notion 里打开一个页面，用右上角 `···` → **Connections** 把这个集成连接到页面上。

- 建库（二选一）：

  ```bash
  # 新用户：在这个页面下自动建“Bill2Notion · 账单”和“Bill2Notion · 商户规则”
  b2n init --parent <页面链接>

  # 老用户：纳管原来的账单库（只新增字段、不删除，并为历史行回填 Import Key）
  b2n init --adopt <原账单库链接>
  ```

  数据库 id 会保存在 `~/.config/bill2notion/config.toml`，之后不用再填 `NOTION_DATA_SOURCE_ID`。
  也可以继续 `duplicate` 原来的[账单导入Notion模板](https://tsinglin.notion.site/Notion-Dashboard-2aa99f72bada807082e7ee900eae92d6)，再用 `--adopt` 纳管它。

- 运行 `b2n doctor` 检查依赖、连接和数据库。

## 命令行用法

```bash
b2n parse 账单.zip --password 123456      # 解析、清洗、分类、去重，结果写到 out/
b2n push out/                             # 写入 Notion；中途失败重跑同一命令即可续传
b2n summary out/                          # 按分类、按标记汇总

b2n import 账单.zip --password 123456     # 一步完成 parse + push（定时任务用）
b2n rollback --batch "2026-12-06T09:30 wechatpay"   # 撤销整批导入
b2n learn                                 # 把你在 Notion 里改过的分类学成规则（先列清单，--apply 才写入）
```

所有命令都向标准输出打印一个 JSON 对象（加 `--human` 显示为易读格式），出错时返回非 0 退出码和 `{"error": {"code", "message", "hint"}}`。

| 命令 | 作用 |
| --- | --- |
| `b2n doctor` | 检查依赖，判断直连或 MCP 模式，查找已有数据库 |
| `b2n init --parent <页面>` / `--adopt <数据库>` | 建库或纳管旧库 |
| `b2n schema --ddl` | 输出建库 DDL（MCP 模式） |
| `b2n queries <文件>` | MCP 模式：生成去重和读规则所需的查询 |
| `b2n parse <文件>` | 解析账单，输出摘要和未知商户 |
| `b2n apply --classifications <文件>` | 校验并合并 AI 给出的分类 |
| `b2n classify` | 用配置的模型给未知商户分类（可选） |
| `b2n push <目录>` | 直连模式写入 |
| `b2n summary <目录>` | 汇总，供向用户汇报 |
| `b2n rollback --batch <id>` | 整批回滚 |
| `b2n learn [--days 90] [--apply]` | 从你在 Notion 里改过的分类学习商户规则（直连模式） |
| `b2n import <文件>` | parse + （可选）classify + push |
| `b2n fetch-email` | 从邮箱下载账单，`--import` 接着导入 |

### 分类

- 预置分类在 [`rules/categories.yaml`](src/bill2notion/rules/categories.yaml)。建库后以 Notion 里“Category”的选项为准，你可以在 Notion 里增删改；也可以在建库时用 `--categories` 传入自己的分类。
- 在“Bill2Notion · 商户规则”里加一行（Pattern、Match、Field、Category，Source 选“用户”），以后同样的商户就按你的规则分类，优先级最高。
- 也可以直接在账单库里改分类，然后运行 `b2n learn`：它扫描最近 90 天（`--days` 可改）的账单行，对同一个交易对方，如果多数行是你设的分类而规则给不出这个结果，就列出“新建/修改规则”的清单；确认后 `b2n learn --apply` 写入规则库（Source 为“用户”），只写其中几条用 `--only <交易对方>`。个人转账、退款、内部流转等行不参与学习。
- 你在 Notion 里改过的分类和去掉的 `needs_review` 会一直保留：之后交易状态变化（例如退款）时只更新状态、标记和关联，不会覆盖你的修改。
- 命令行没有 agent 时，可以接一个兼容 OpenAI 接口的模型（也可以是本地 Ollama）给未知商户分类，在 `.env` 里设置 `B2N_LLM_BASE_URL`、`B2N_LLM_MODEL`、`B2N_LLM_API_KEY`。发给模型的只有交易对方和去掉单号的商品名，不含金额、单号、账号，个人转账不会发送。不配置时未知商户标记为 `needs_review`。

## 在 AI agent 里使用（Agent Skill）

`skills/bill2notion/` 是一个 Agent Skill：agent 读 `SKILL.md`，用 `scripts/b2n.py` 完成所有解析和写入，自己只负责给未知商户分类、向你汇报。agent 不会直接读取账单内容。

- **Claude Code**：把 `skills/bill2notion` 复制到 `~/.claude/skills/`（或项目的 `.claude/skills/`）。
- **Claude.ai 等需要上传的客户端**：运行 `uv run python skills/build_skill.py`，把生成的 `dist/bill2notion-skill.zip` 作为自定义 Skill 上传。这个压缩包自带核心库，沙箱里不用联网安装。

写入 Notion 有两种模式，`b2n doctor` 会自动判断：

- **直连**：有 `NOTION_TOKEN` 且能访问 api.notion.com 时，由脚本直接写入。
- **MCP**：没有 token 或沙箱不能联网时，脚本生成现成的 `notion-create-pages` 调用参数（每批最多 100 行），由 agent 通过官方 Notion MCP 写入。

## 邮箱自动化

原来的流程仍然可用：在微信/支付宝里申请导出账单到邮箱，然后把解压密码用**自己的邮箱发给自己**，标题必须是：

```text
wechatpay解压密码123456
alipay解压密码123456
```

<details>
<summary>导出账单与密码邮件示例</summary>
<div align="center">
  <img src="./image/bill_get/wechatpay_bill.png" alt="wechatpay_bill" style="width:100%; height:auto;"/>
  <img src="./image/bill_get/alipay_bill.png" alt ="aliapy_bill" style="width:100%; height:auto;"/>
  <img src="./image/alipay_password.jpg" alt="alipay_password" style="width:40%; height:auto;"/>
</div>
</details>

在 `.env` 中配置 `EMAIL_USERNAME`、`EMAIL_PASSWORD`（IMAP 授权码）、`EMAIL_IMAP_URL`（邮箱需开通 IMAP，例如 [163 邮箱](https://help.mail.163.com/faqDetail.do?code=d7a5dc8471cd0c0e8b4b8f4f8e49998b374173cfe9171305fa1ce630d7f67ac2a5feb28b66796d3b)、[QQ 邮箱](https://i.mail.qq.com/app/app_register_help/imap_163.html)），然后：

```bash
python main.py                                 # 按提示输入 0 微信 / 1 支付宝 / 2 全部
b2n fetch-email --platform wechatpay --import   # 同样的事，适合定时任务
```

## 开发

```bash
uv sync
uv run pytest          # 全部离线，Notion 用 fake 实现
uv run ruff check .
```

改造方案与设计取舍见代码注释；解析结果的 JSON Schema 在 [`schema/transaction.schema.json`](schema/transaction.schema.json)。

## 下一步计划

- `b2n learn`：从你在 Notion 里手动改过的分类中学习规则
- GitHub Actions 定时导入模板
- 本地 stdio MCP server（`b2n mcp`）

## Star History


[![Star History Chart](https://api.star-history.com/svg?repos=tsinglinrain/WeChatPay_to_Notion&type=Date)](https://star-history.com/#tsinglinrain/WeChatPay_to_Notion&Date)
