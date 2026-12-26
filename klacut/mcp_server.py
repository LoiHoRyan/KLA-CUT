"""MCP server (stdio, JSON-RPC 2.0) - cho Codex / Claude Code / bat ky MCP client dieu khien trinh dung.

Khong can thu vien ngoai. Chay:  python -m klacut.mcp_server --project DUONG_DAN_DU_AN
"""
from __future__ import annotations

import base64
import json
import os
import sys
import traceback
from pathlib import Path

from . import __version__
from .commands import REGISTRY, normalize_name
from .session import Session

SERVER_TOOLS = {
    "project_open": {"description": "Mở dự án có sẵn (thư mục chứa project.json). Bắt buộc nếu server chưa được chỉ định --project.",
                     "inputSchema": {"type": "object", "properties": {"path": {"type": "string", "description": "thu muc du an"}},
                                     "required": ["path"]}},
    "project_new": {"description": "Tạo dự án mới (thư mục) và mở nó. Mặc định 1080x1920 30fps (dọc 9:16).",
                    "inputSchema": {"type": "object", "properties": {
                        "path": {"type": "string"}, "name": {"type": "string"},
                        "width": {"type": "integer"}, "height": {"type": "integer"}, "fps": {"type": "integer"}},
                        "required": ["path"]}},
}


class Server:
    def __init__(self, project: str | None):
        self.sess: Session | None = None
        p = project or os.environ.get("KLACUT_PROJECT")
        if p and (Path(p) / "project.json").exists():
            self.sess = Session.open(p)

    # ------------------------------------------------------------ tools
    def tool_list(self) -> list[dict]:
        tools = [{"name": n, **d} for n, d in SERVER_TOOLS.items()]
        for c in REGISTRY.values():
            tools.append({"name": c.name, "description": f"[{c.kind}] {c.desc}", "inputSchema": c.schema()})
        return tools

    def call(self, name: str, args: dict) -> list[dict]:
        name = normalize_name(name)
        if name == "project_open":
            self.sess = Session.open(args["path"])
            return [self._text({"opened": str(self.sess.dir)})]
        if name == "project_new":
            self.sess = Session.create(args["path"], args.get("name"), args.get("width", 1080),
                                       args.get("height", 1920), args.get("fps", 30))
            return [self._text({"created": str(self.sess.dir)})]
        if self.sess is None:
            raise RuntimeError("Chưa mở dự án. Gọi project_open(path) hoặc project_new(path) trước.")
        res = self.sess.execute(name, args, actor="agent")
        out = [self._text(res)]
        if name in ("contact_sheet", "frame_grab", "ref_view", "timeline_frames", "ref_compare") and isinstance(res, dict) \
                and res.get("path"):
            f = Path(res["path"])
            if f.exists() and f.stat().st_size < 3_000_000:
                out.append({"type": "image", "data": base64.b64encode(f.read_bytes()).decode(), "mimeType": "image/jpeg"})
        return out

    @staticmethod
    def _text(obj) -> dict:
        return {"type": "text", "text": json.dumps(obj, ensure_ascii=False, indent=2, default=str)}

    # ------------------------------------------------------------ rpc
    def handle(self, msg: dict) -> dict | None:
        method, mid = msg.get("method"), msg.get("id")
        params = msg.get("params") or {}
        if mid is None:        # notification
            return None
        try:
            if method == "initialize":
                result = {"protocolVersion": params.get("protocolVersion", "2024-11-05"),
                          "capabilities": {"tools": {}},
                          "serverInfo": {"name": "klacut", "version": __version__},
                          "instructions": "Trình dựng video KLACUT. Mở dự án bằng project_open, xem timeline_show, "
                                          "luôn xin bạn duyệt kế hoạch trước khi cắt. Mọi thay đổi Undo được. Luôn dùng tiếng Việt có dấu."}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": self.tool_list()}
            elif method == "tools/call":
                try:
                    content = self.call(params["name"], params.get("arguments") or {})
                    result = {"content": content, "isError": False}
                except Exception as e:   # loi cong cu -> tra ve cho agent tu sua, khong sap server
                    result = {"content": [{"type": "text", "text": f"LOI: {e}"}], "isError": True}
            else:
                return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}}
            return {"jsonrpc": "2.0", "id": mid, "result": result}
        except Exception as e:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": str(e),
                                                           "data": traceback.format_exc()[-800:]}}

    def serve(self) -> None:
        stdin = sys.stdin
        for line in stdin:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception:
                continue
            resp = self.handle(msg)
            if resp is not None:
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()


def main(argv: list[str] | None = None) -> None:
    argv = list(sys.argv[1:] if argv is None else argv)
    project = None
    if "--project" in argv:
        project = argv[argv.index("--project") + 1]
    elif "-p" in argv:
        project = argv[argv.index("-p") + 1]
    from .agent_cli import ensure_stdio
    ensure_stdio()                                  # bản .exe dạng cửa sổ: stdin/stdout có thể None
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stdin.reconfigure(encoding="utf-8")
    Server(project).serve()


if __name__ == "__main__":
    main()
