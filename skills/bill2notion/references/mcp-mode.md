# MCP mode details

MCP mode is used when there is no `NOTION_TOKEN` or the sandbox cannot reach
api.notion.com. b2n prepares every Notion call; you only pass the prepared
arguments to the official Notion MCP tools.

## Files in `out/`

| file | use |
| --- | --- |
| `pages_NNN.json` | `notion-create-pages` calls for the ledger, at most 100 pages each |
| `rules_pages_NNN.json` | `notion-create-pages` calls for new agent rules |
| `queries.json` | the queries from `b2n queries` |
| `parse_result.json`, `meta.json` | b2n's state; never edit them |

Each `pages_NNN.json` looks like:

```json
{
  "tool": "notion-create-pages",
  "batch": 1, "batches": 3, "count": 100,
  "data_source_id": "…",
  "import_batch": "2026-12-06T09:30 wechatpay",
  "arguments": {"parent": {"type": "data_source_id", "data_source_id": "…"}, "pages": [ … ]}
}
```

Pass `arguments` as they are. If parse ran without `--data-source-id`, the
parent holds a placeholder: rerun parse with the id instead of editing the file.

## If notion-create-pages rejects the Flags value

The `Flags` multi-select is sent as a JSON array. If the tool rejects that
format, rerun `b2n parse … --mcp-multi-select json` (and `b2n apply` again if
you had run it). Flags are then sent as a JSON string.

## Rollback

`b2n rollback --batch "<import batch>" --mode mcp` prints the query that finds
every row of that import. Move those pages to trash with the Notion MCP.

## Category options

The ledger's 分类 options are the category list. If the user renamed, added or
removed options in Notion, pass the current list with `--categories`.
Otherwise b2n uses its preset list and may reject your classifications.
