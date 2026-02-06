#!/usr/bin/env python3
"""
agent.py
--------
"Agent skill" demo that composes TWO local MCP servers:

1) DB MCP (HR CSV -> SQLite)
   - Tool used: hr_find_people (and fallback hr_query)

2) Documentation MCP (local docs + SQLite/FTS index)
   - Tool used: doc_search
   - Optional: doc_read / resources/read for full content

Goal:
  Find a person in the HR database, then search docs for that person.

This is fully open-source and runnable with Python only.
No Claude/Desktop setup. No proprietary SDKs.

Run:
  python agent.py --person "Ava"
  python agent.py --person "Ava Nguyen" --show-doc
  python agent.py --person "ava.nguyen@example.org" --top-k 5

Project structure:
  ./db_mcp/db_mcp_server.py
  ./db_mcp/data/hr_people.csv
  ./doc_mcp/doc_mcp_server.py
  ./doc_mcp/docs/...

If you add docs, rebuild the index:
  python doc_mcp/build_doc_index.py --docs_dir ./doc_mcp/docs --out_map ./doc_mcp/doc_map.json --out_db ./doc_mcp/doc_index.sqlite
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List

from mcp_stdio_client import MCPStdioClient


PROTOCOL_VERSION = "2025-11-25"


@dataclass
class Person:
    employee_id: Any
    first_name: str
    last_name: str
    email: str
    department: str
    title: str
    location: str
    hire_date: str
    salary: Any
    manager_id: Any

    @property
    def full_name(self) -> str:
        return (self.first_name + " " + self.last_name).strip()

    @classmethod
    def from_row(cls, r: Dict[str, Any]) -> "Person":
        return cls(
            employee_id=r.get("employee_id"),
            first_name=str(r.get("first_name") or ""),
            last_name=str(r.get("last_name") or ""),
            email=str(r.get("email") or ""),
            department=str(r.get("department") or ""),
            title=str(r.get("title") or ""),
            location=str(r.get("location") or ""),
            hire_date=str(r.get("hire_date") or ""),
            salary=r.get("salary"),
            manager_id=r.get("manager_id"),
        )


def _structured(tool_resp_msg: Dict[str, Any]) -> Dict[str, Any]:
    """
    For our demo MCP servers, tools/call returns:
      {"result": {"content":[...], "structuredContent": <json>, "isError": bool}}
    """
    result = tool_resp_msg.get("result") or {}
    if isinstance(result, dict) and "structuredContent" in result:
        return result["structuredContent"]
    return result  # fallback


def _sql_escape_literal(s: str) -> str:
    # Safe enough for demo purposes; doubles single quotes.
    # The DB MCP is read-only, so risk is limited, but we still avoid breaking SQL syntax.
    return s.replace("'", "''")


def find_people(db: MCPStdioClient, query: str, *, limit: int = 5) -> List[Person]:
    q = (query or "").strip()
    if not q:
        return []

    # If it looks like an email, use SQL for flexible match.
    if "@" in q:
        needle = _sql_escape_literal(q.lower())
        sql = (
            "SELECT * FROM employees "
            f"WHERE lower(email) LIKE '%{needle}%' "
            "ORDER BY last_name, first_name"
        )
        resp = db.tools_call("hr_query", {"sql": sql, "limit": int(limit)})
        data = _structured(resp)
        rows = data.get("rows") or []
        return [Person.from_row(r) for r in rows]

    # If the user typed a full name, hr_find_people won't match "Ava Nguyen" directly.
    # Use SQL for flexible matching against concatenated full name.
    if " " in q:
        needle = _sql_escape_literal(q.lower())
        sql = (
            "SELECT * FROM employees "
            f"WHERE lower(first_name || ' ' || last_name) LIKE '%{needle}%' "
            f"   OR lower(last_name || ' ' || first_name) LIKE '%{needle}%' "
            "ORDER BY last_name, first_name"
        )
        resp = db.tools_call("hr_query", {"sql": sql, "limit": int(limit)})
        data = _structured(resp)
        rows = data.get("rows") or []
        return [Person.from_row(r) for r in rows]

    # Default: structured tool (substring match on first or last)
    resp = db.tools_call("hr_find_people", {"name_contains": q, "limit": int(limit)})
    data = _structured(resp)
    rows = data.get("rows") or []
    return [Person.from_row(r) for r in rows]


def search_docs_for_person(doc: MCPStdioClient, person: Person, *, top_k: int = 5) -> Dict[str, Any]:
    # Try a few increasingly broad queries.
    queries = [
        person.full_name,
        person.email,
        f"{person.first_name} {person.last_name} {person.department}",
        f"{person.last_name} {person.department}",
        person.department,
    ]

    results: List[Dict[str, Any]] = []
    seen = set()
    queries_tried: List[str] = []

    for q in queries:
        if not q or q in seen:
            continue
        seen.add(q)
        queries_tried.append(q)

        resp = doc.tools_call("doc_search", {"query": q, "top_k": int(top_k)})
        data = _structured(resp)
        matches = data.get("matches") or []
        if matches:
            results.append({"query": q, "matches": matches})

    return {"queries_tried": queries_tried, "hits": results}


def main() -> int:
    here = Path(os.path.dirname(__file__)).resolve()
    default_csv = here / "db_mcp" / "data" / "hr_people.csv"

    ap = argparse.ArgumentParser()
    ap.add_argument("--person", required=True, help="Name or email to look up in the HR DB (e.g., 'Ava', 'Ava Nguyen', 'ava.nguyen@example.org').")
    ap.add_argument("--csv", default=str(default_csv), help="Path to HR CSV (defaults to this repo's sample).")
    ap.add_argument("--top-k", type=int, default=5, help="How many doc matches to return per query.")
    ap.add_argument("--pick", type=int, default=0, help="If multiple people match, pick index (0-based).")
    ap.add_argument("--show-doc", action="store_true", help="Read and print the top matching doc text (truncated).")
    ap.add_argument("--max-chars", type=int, default=2000, help="Max chars to print when --show-doc is used.")
    args = ap.parse_args()

    db_server = here / "db_mcp" / "db_mcp_server.py"
    doc_server = here / "doc_mcp" / "doc_mcp_server.py"

    # Start MCP servers
    db = MCPStdioClient([sys.executable, str(db_server), str(args.csv)], cwd=str(here), name="db_mcp")
    doc = MCPStdioClient([sys.executable, str(doc_server)], cwd=str(here), name="doc_mcp")

    try:
        db.initialize(protocol_version=PROTOCOL_VERSION, client_name="agent-skill-db", client_version="1.0.0")
        doc.initialize(protocol_version=PROTOCOL_VERSION, client_name="agent-skill-doc", client_version="1.0.0")

        people = find_people(db, args.person, limit=10)
        if not people:
            print(json.dumps({"error": "No matching people found.", "query": args.person}, indent=2))
            return 1

        pick = int(args.pick)
        if pick < 0 or pick >= len(people):
            pick = 0

        person = people[pick]

        # Print matches list for transparency
        matches_list = [
            {"i": i, "employee_id": p.employee_id, "name": p.full_name, "email": p.email, "department": p.department, "title": p.title}
            for i, p in enumerate(people)
        ]

        doc_hits = search_docs_for_person(doc, person, top_k=int(args.top_k))

        out: Dict[str, Any] = {
            "input": {"person_query": args.person, "csv": str(args.csv)},
            "people_matches": matches_list,
            "selected_person": {
                "employee_id": person.employee_id,
                "full_name": person.full_name,
                "email": person.email,
                "department": person.department,
                "title": person.title,
                "location": person.location,
                "hire_date": person.hire_date,
                "manager_id": person.manager_id,
            },
            "doc_search": doc_hits,
        }

        # Optionally read the top doc
        if args.show_doc and doc_hits.get("hits"):
            top = doc_hits["hits"][0]["matches"][0]
            doc_id = top.get("doc_id")
            if isinstance(doc_id, str) and doc_id:
                read_resp = doc.tools_call("doc_read", {"doc_id": doc_id, "max_chars": int(args.max_chars)})
                out["top_doc_read"] = _structured(read_resp)

        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0

    finally:
        doc.close()
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
