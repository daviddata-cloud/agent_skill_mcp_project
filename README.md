# Agent Skill Demo: Find Person (DB MCP) → Search Docs (Doc MCP)

This repository is a **fully open-source**, **runnable** example of an "agent skill" that composes **two local MCP servers**
over **stdio** (newline-delimited JSON-RPC 2.0):

1. **DB MCP**: loads an HR `people.csv` (with **3 metadata lines**) into **SQLite** and exposes read-only tools.
2. **Doc MCP**: exposes local docs as MCP resources and provides full-text search (SQLite FTS5 when available).

The agent workflow:

1. **Find a person** in HR (DB MCP)
2. **Search documentation** for that person (Doc MCP)

No Claude/Desktop setup required. No proprietary SDKs.

---

## Quick start

### 1) Run the agent demo

```bash
python agent.py --person "Ava"
python agent.py --person "Ava Nguyen" --show-doc
python agent.py --person "ava.nguyen@example.org"
```

Output is JSON describing:
- all matching people
- the selected person
- doc search results (and optionally top document text)

### 2) Rebuild the documentation index (after adding docs)

If you add `.md` or `.txt` files in `./doc_mcp/docs/`, rebuild the index:

```bash
python doc_mcp/build_doc_index.py --docs_dir ./doc_mcp/docs --out_map ./doc_mcp/doc_map.json --out_db ./doc_mcp/doc_index.sqlite
```

---

## Project layout

- `agent.py` — the "skill" orchestrator
- `mcp_stdio_client.py` — minimal MCP stdio client helper
- `db_mcp/` — DB MCP server + sample HR CSV
- `doc_mcp/` — Documentation MCP server + docs + search index

---

## Notes

- The sample HR CSV is **synthetic**.
- The DB MCP server enforces **read-only** SQL (SELECT/WITH only).
- The Doc MCP server supports:
  - `doc_search` tool (FTS when available)
  - `doc_read` tool
  - `resources/list` and `resources/read`

---

## License

MIT
