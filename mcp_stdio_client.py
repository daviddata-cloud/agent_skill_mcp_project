#!/usr/bin/env python3
"""
mcp_stdio_client.py
-------------------
A tiny, dependency-free MCP (Model Context Protocol) stdio client helper.

- Starts an MCP server subprocess (stdio transport)
- Sends newline-delimited JSON-RPC 2.0 requests
- Receives newline-delimited JSON-RPC 2.0 responses

This is designed for *demo / agency sharing*:
- No Claude/Desktop setup required
- No proprietary SDKs required
- Python standard library only

Transport reference:
  MCP stdio (newline-delimited JSON-RPC 2.0)
  https://modelcontextprotocol.io/specification/2025-11-25/basic/transports
"""
from __future__ import annotations

import json
import queue
import subprocess
import sys
import threading
import time
from typing import Any, Dict, List, Optional


def _json_one_line(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


class MCPStdioClient:
    """
    Minimal stdio client for MCP servers.

    This client assumes *sequential* requests (no concurrent outstanding request IDs).
    It still uses a reader thread so we can enforce timeouts safely across platforms.
    """

    def __init__(
        self,
        command: List[str],
        *,
        cwd: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
        name: str = "mcp-server",
    ):
        self.name = name
        self.proc = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            cwd=cwd,
            env=env,
        )
        if not self.proc.stdin or not self.proc.stdout or not self.proc.stderr:
            raise RuntimeError("Failed to start MCP server process with stdio pipes.")

        self._next_id = 1
        self._stdout_q: "queue.Queue[Dict[str, Any]]" = queue.Queue()
        self._stdout_thread = threading.Thread(target=self._read_stdout, daemon=True)
        self._stderr_thread = threading.Thread(target=self._forward_stderr, daemon=True)
        self._stdout_thread.start()
        self._stderr_thread.start()

    def _read_stdout(self) -> None:
        assert self.proc.stdout
        for line in self.proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
                if isinstance(msg, dict):
                    self._stdout_q.put(msg)
            except json.JSONDecodeError:
                # Server MUST NOT output non-JSON on stdout; ignore to be resilient.
                continue

    def _forward_stderr(self) -> None:
        assert self.proc.stderr
        for line in self.proc.stderr:
            # Keep server logs visible; prefix for clarity.
            sys.stderr.write(f"[{self.name}] {line}")
            sys.stderr.flush()

    def send(self, msg: Dict[str, Any]) -> None:
        assert self.proc.stdin
        self.proc.stdin.write(_json_one_line(msg) + "\n")
        self.proc.stdin.flush()

    def request(self, method: str, params: Optional[Dict[str, Any]] = None, *, timeout_s: float = 10.0) -> Dict[str, Any]:
        req_id = self._next_id
        self._next_id += 1

        self.send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}})

        deadline = time.monotonic() + float(timeout_s)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"Timed out waiting for response to {method} (id={req_id}).")
            try:
                msg = self._stdout_q.get(timeout=remaining)
            except queue.Empty:
                raise TimeoutError(f"Timed out waiting for response to {method} (id={req_id}).")
            if msg.get("id") == req_id:
                return msg
            # Ignore unrelated messages (e.g., notifications)

    def notify(self, method: str, params: Optional[Dict[str, Any]] = None) -> None:
        self.send({"jsonrpc": "2.0", "method": method, "params": params or {}})

    def initialize(self, *, protocol_version: str = "2025-11-25", client_name: str = "agent-skill", client_version: str = "1.0.0") -> Dict[str, Any]:
        resp = self.request(
            "initialize",
            {
                "protocolVersion": protocol_version,
                "capabilities": {},
                "clientInfo": {"name": client_name, "version": client_version},
            },
            timeout_s=10.0,
        )
        # per spec, send initialized notification after initialize response
        self.notify("notifications/initialized", {})
        return resp

    def tools_list(self) -> Dict[str, Any]:
        return self.request("tools/list", {}, timeout_s=10.0)

    def tools_call(self, name: str, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        return self.request("tools/call", {"name": name, "arguments": arguments or {}}, timeout_s=20.0)

    def resources_list(self) -> Dict[str, Any]:
        return self.request("resources/list", {}, timeout_s=10.0)

    def resources_read(self, uri: str) -> Dict[str, Any]:
        return self.request("resources/read", {"uri": uri}, timeout_s=20.0)

    def close(self) -> None:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
        except Exception:
            pass
        try:
            self.proc.terminate()
        except Exception:
            pass
        try:
            self.proc.wait(timeout=2)
        except Exception:
            pass
