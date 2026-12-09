"""End-to-end & security test suite for Web Local Agent Bridge + JS Parser."""

from __future__ import annotations

import http.client
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "bridge"))

import server  # noqa: E402
from tools import LocalWorkspaceEngine  # noqa: E402


class TestToolsAndSandbox(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self._tmp.name) / "workspace"
        self.outside = Path(self._tmp.name) / "outside.txt"
        self.ws.mkdir(parents=True)
        self.outside.write_text("TOP SECRET", encoding="utf-8")
        (self.ws / "src").mkdir()
        (self.ws / "src" / "hello.py").write_text(
            "def greet(name):\n    return f'Hello, {name}!'\n\nprint(greet('Agent'))\n",
            encoding="utf-8",
        )
        (self.ws / "notes_zh.txt").write_bytes("第一行\r\n第二行\r\n第三行\r\n".encode("utf-8"))
        self.state_dir = Path(self._tmp.name) / "state"
        self.engine = LocalWorkspaceEngine(self.ws, allow_shell=True, state_dir=self.state_dir)

    def tearDown(self) -> None:
        self.engine.shutdown()
        self._tmp.cleanup()

    def test_read_list_search_grep(self) -> None:
        r_list = self.engine.execute("list_dir", {"path": ".", "depth": 3})
        self.assertTrue(r_list["ok"], r_list)
        self.assertIn("hello.py", r_list["output"])
        self.assertIn("notes_zh.txt", r_list["output"])

        r_read = self.engine.execute("read_file", {"path": "src/hello.py", "start_line": 1, "end_line": 2})
        self.assertTrue(r_read["ok"], r_read)
        self.assertIn("1 | def greet(name):", r_read["output"])
        self.assertIn("more lines remaining", r_read["output"])

        r_find = self.engine.execute("search_files", {"pattern": "*.py"})
        self.assertTrue(r_find["ok"], r_find)
        self.assertIn("src/hello.py", r_find["output"])

        r_grep = self.engine.execute("grep_text", {"query": "greet", "glob": "*.py"})
        self.assertTrue(r_grep["ok"], r_grep)
        self.assertIn("src/hello.py:1:", r_grep["output"])

    def test_write_edit_delete_and_undo(self) -> None:
        # Write new file
        r_write = self.engine.execute("write_file", {"path": "docs/new.md", "content": "# Title\nBody\n"})
        self.assertTrue(r_write["ok"], r_write)
        self.assertTrue((self.ws / "docs" / "new.md").exists())

        # Edit existing CRLF file preserving CRLF
        r_edit = self.engine.execute("edit_file", {"path": "notes_zh.txt", "old": "第二行", "new": "修改后的第二行"})
        self.assertTrue(r_edit["ok"], r_edit)
        raw_after = (self.ws / "notes_zh.txt").read_bytes()
        self.assertIn(b"\r\n", raw_after)
        self.assertIn("修改后的第二行", raw_after.decode("utf-8"))

        # Undo edit
        u1 = self.engine.undo_last()
        self.assertTrue(u1["ok"], u1)
        self.assertEqual((self.ws / "notes_zh.txt").read_text(encoding="utf-8").splitlines()[1], "第二行")

        # Delete & undo resurrection
        r_del = self.engine.execute("delete_file", {"path": "docs/new.md"})
        self.assertTrue(r_del["ok"], r_del)
        self.assertFalse((self.ws / "docs" / "new.md").exists())

        u2 = self.engine.undo_last()
        self.assertTrue(u2["ok"], u2)
        self.assertTrue((self.ws / "docs" / "new.md").exists())

        # Undo initial write removes created file
        u3 = self.engine.undo_last()
        self.assertTrue(u3["ok"], u3)
        self.assertFalse((self.ws / "docs" / "new.md").exists())

    def test_sandbox_escapes_blocked(self) -> None:
        for bad_path in (
            "../outside.txt",
            "src/../../outside.txt",
            str(self.outside),
            r"\\evil-host\share\secret.txt",
            "foo\x00bar.txt",
        ):
            res = self.engine.execute("read_file", {"path": bad_path})
            self.assertFalse(res["ok"], f"Path should have been blocked: {bad_path}")
            self.assertTrue(
                "Access denied" in res["error"] or "Invalid" in res["error"] or "outside" in res["error"],
                res,
            )

    def test_run_command_and_no_shell(self) -> None:
        r_cmd = self.engine.execute("run_command", {"command": 'python -c "print(\'你好Agent\')"'})
        self.assertTrue(r_cmd["ok"], r_cmd)
        self.assertIn("Exit code: 0", r_cmd["output"])
        self.assertIn("你好Agent", r_cmd["output"])

        locked = LocalWorkspaceEngine(self.ws, allow_shell=False, state_dir=self.state_dir)
        r_denied = locked.execute("run_command", {"command": "echo hi"})
        locked.shutdown()
        self.assertFalse(r_denied["ok"])
        self.assertIn("disabled", r_denied["error"])

    def test_v2_full_power_tools_and_seatbelts(self) -> None:
        fp = LocalWorkspaceEngine(self.ws, allow_shell=True, full_access=True, state_dir=self.state_dir)
        self.addCleanup(fp.shutdown)

        # Full-access can read outside workspace
        r_out = fp.execute("read_file", {"path": str(self.outside)})
        self.assertTrue(r_out["ok"], r_out)
        self.assertIn("TOP SECRET", r_out["output"])

        # OS-critical seatbelt still blocks writing into C:\Windows even in full_access mode
        r_sys = fp.execute("write_file", {"path": r"C:\Windows\System32\wla_should_block.txt", "content": "x"})
        self.assertFalse(r_sys["ok"], r_sys)
        self.assertIn("seatbelt", r_sys["error"].lower())

        # Catastrophic command seatbelt blocks OS-destroying commands
        for bad_cmd in ("format C: /q", "rd /s /q C:\\", "diskpart"):
            r_bad = fp.execute("run_command", {"command": bad_cmd})
            self.assertFalse(r_bad["ok"], f"Should block: {bad_cmd}")
            self.assertIn("Blocked", r_bad["error"])

        # run_python executes multi-line UTF-8 Python seamlessly
        r_py = fp.execute("run_python", {"code": "x = [1, 2, 3]\nprint('SUM=', sum(x), '中文OK')"})
        self.assertTrue(r_py["ok"], r_py)
        self.assertIn("SUM= 6 中文OK", r_py["output"])

        # move_or_copy (copy then move)
        r_cp = fp.execute("move_or_copy", {"src": "src/hello.py", "dst": "src/hello_copy.py", "mode": "copy"})
        self.assertTrue(r_cp["ok"], r_cp)
        self.assertTrue((self.ws / "src" / "hello_copy.py").exists())
        r_mv = fp.execute("move_or_copy", {"src": "src/hello_copy.py", "dst": "moved.py", "mode": "move"})
        self.assertTrue(r_mv["ok"], r_mv)
        self.assertTrue((self.ws / "moved.py").exists())
        self.assertFalse((self.ws / "src" / "hello_copy.py").exists())

        # read_document on real generated .docx, .xlsx, .pptx, .zip, .html
        import docx
        import openpyxl
        import zipfile
        from pptx import Presentation

        d = docx.Document()
        d.add_paragraph("Web Local Agent Full Power DOCX")
        d.save(str(self.ws / "demo.docx"))
        self.assertIn("Web Local Agent Full Power DOCX", fp.execute("read_document", {"path": "demo.docx"})["output"])

        wb = openpyxl.Workbook()
        wb.active.append(["Name", "Score"])
        wb.active.append(["DeepSeek", 99])
        wb.save(str(self.ws / "demo.xlsx"))
        r_xlsx = fp.execute("read_document", {"path": "demo.xlsx"})
        self.assertTrue(r_xlsx["ok"], r_xlsx)
        self.assertIn("DeepSeek | 99", r_xlsx["output"])

        prs = Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[0])
        slide.shapes.title.text = "Web Local Agent Slide Title"
        prs.save(str(self.ws / "demo.pptx"))
        self.assertIn("Web Local Agent Slide Title", fp.execute("read_document", {"path": "demo.pptx"})["output"])

        with zipfile.ZipFile(self.ws / "demo.zip", "w") as zf:
            zf.writestr("inside.txt", "hello")
        self.assertIn("inside.txt", fp.execute("read_document", {"path": "demo.zip"})["output"])

        # system_info summary & disks
        r_sysinfo = fp.execute("system_info", {"scope": "summary"})
        self.assertTrue(r_sysinfo["ok"], r_sysinfo)
        self.assertIn("FULL-ACCESS", r_sysinfo["output"])

    def test_v3_patch_lint_outline_tasks_ocr_and_mcp(self) -> None:
        fp = LocalWorkspaceEngine(self.ws, allow_shell=True, full_access=True, state_dir=self.state_dir)
        try:
            # 1. Auto-Lint catches Python & JS syntax errors immediately on write/edit
            r_bad_py = fp.execute("write_file", {"path": "broken.py", "content": "def oops(:\n    pass\n"})
            self.assertTrue(r_bad_py["ok"], r_bad_py)
            self.assertIn("SYNTAX ERROR", r_bad_py["output"])

            r_good_js = fp.execute("write_file", {"path": "ok.cjs", "content": "function add(a, b) { return a + b; }\nmodule.exports = { add };\n"})
            self.assertTrue(r_good_js["ok"], r_good_js)
            self.assertIn("Node.js syntax OK", r_good_js["output"])

            # 2. Multi-file Codex apply_patch (Update + Add + Delete) + Auto-Lint + Batch Checkpoint Rollback
            fp.begin_checkpoint()
            patch_str = """*** Begin Patch
*** Update File: src/hello.py
@@
 def greet(name):
-    return f'Hello, {name}!'
+    return f'Hi, {name}!'
*** Add File: src/util.py
+def double(x):
+    return x * 2
*** Delete File: broken.py
*** End Patch"""
            r_patch = fp.execute("apply_patch", {"patch": patch_str})
            fp.end_checkpoint()
            self.assertTrue(r_patch["ok"], r_patch)
            self.assertIn("[UPDATE] src/hello.py", r_patch["output"])
            self.assertIn("Python syntax OK", r_patch["output"])
            self.assertTrue((self.ws / "src" / "util.py").exists())
            self.assertFalse((self.ws / "broken.py").exists())

            # Roll back ALL 3 file mutations in ONE batch checkpoint undo!
            u_batch = fp.undo_last(scope="batch")
            self.assertTrue(u_batch["ok"], u_batch)
            self.assertEqual(u_batch["count"], 3)
            self.assertIn("Hello", (self.ws / "src" / "hello.py").read_text(encoding="utf-8"))
            self.assertFalse((self.ws / "src" / "util.py").exists())
            self.assertTrue((self.ws / "broken.py").exists())

            # 3. code_outline + project_context
            (self.ws / "AGENTS.md").write_text("# Project Rules\nRun pytest before pushing.\n", encoding="utf-8")
            r_out = fp.execute("code_outline", {"path": "."})
            self.assertTrue(r_out["ok"], r_out)
            self.assertIn("def greet(name)", r_out["output"])
            self.assertIn("function add", r_out["output"])

            r_ctx = fp.execute("project_context", {"path": "."})
            self.assertTrue(r_ctx["ok"], r_ctx)
            self.assertIn("Run pytest before pushing", r_ctx["output"])

            # 4. Background tasks: start_task -> list_tasks -> task_logs -> task_input -> task_kill
            r_bg = fp.execute(
                "start_task",
                {
                    "command": 'python -u -c "import sys; print(\'BG_READY\'); line=sys.stdin.readline().strip(); print(\'ECHO:\'+line); import time; time.sleep(30)"',
                    "wait_ms": 1200,
                },
            )
            self.assertTrue(r_bg["ok"], r_bg)
            self.assertIn("BG_READY", r_bg["output"])
            tid = r_bg["output"].split("`")[1]

            r_in = fp.execute("task_input", {"task_id": tid, "text": "WLA_V3"})
            self.assertTrue(r_in["ok"], r_in)
            import time as _t
            _t.sleep(0.4)
            r_logs = fp.execute("task_logs", {"task_id": tid, "tail": 20})
            self.assertTrue(r_logs["ok"], r_logs)
            self.assertIn("ECHO:WLA_V3", r_logs["output"])

            r_list = fp.execute("list_tasks", {})
            self.assertIn(tid, r_list["output"])
            r_kill = fp.execute("task_kill", {"task_id": tid})
            self.assertTrue(r_kill["ok"], r_kill)

            # 5. Native Windows 11 WinRT OCR on a freshly rendered PNG
            from PIL import Image, ImageDraw
            img = Image.new("RGB", (480, 120), "white")
            draw = ImageDraw.Draw(img)
            draw.text((24, 38), "AGENT 2026 TEST", fill="black")
            img_path = self.ws / "ocr_sample.png"
            img.save(str(img_path))
            r_ocr = fp.execute("ocr_image", {"path": "ocr_sample.png"})
            self.assertTrue(r_ocr["ok"], r_ocr)
            self.assertIn("2026", r_ocr["output"])

            # 6. Portable real Stdio MCP Hub JSON-RPC 2.0 test using an in-test Python mock MCP server
            mock_mcp_py = self.ws / "_mock_mcp_server.py"
            mock_mcp_py.write_text(
                "\n".join([
                    "import json, sys",
                    "while True:",
                    "    line = sys.stdin.readline()",
                    "    if not line:",
                    "        break",
                    "    line = line.strip()",
                    "    if not line:",
                    "        continue",
                    "    msg = json.loads(line)",
                    "    mid = msg.get('id')",
                    "    m = msg.get('method')",
                    "    if m == 'initialize':",
                    "        res = {'protocolVersion':'2024-11-05','capabilities':{},'serverInfo':{'name':'mock','version':'1.0'}}",
                    "    elif m == 'tools/list':",
                    "        res = {'tools':[{'name':'echo_ping','description':'Echo test','inputSchema':{'type':'object','properties':{'msg':{'type':'string'}}}}]}",
                    "    elif m == 'tools/call':",
                    "        val = (msg.get('params',{}).get('arguments') or {}).get('msg','ok')",
                    "        res = {'content':[{'type':'text','text':f'PONG:{val}'}]}",
                    "    else:",
                    "        continue",
                    "    if mid is not None:",
                    "        sys.stdout.write(json.dumps({'jsonrpc':'2.0','id':mid,'result':res}) + '\\n')",
                    "        sys.stdout.flush()",
                ]) + "\n",
                encoding="utf-8",
            )
            mock_cfg = self.ws / "_mock_mcp_servers.json"
            mock_cfg.write_text(
                json.dumps({"mcpServers": {"mock-echo": {"description": "Portable test MCP", "command": sys.executable, "args": ["-u", str(mock_mcp_py)]}}}),
                encoding="utf-8",
            )
            fp.mcp_hub.config_path = mock_cfg
            r_mcp_list = fp.execute("mcp_list", {})
            self.assertTrue(r_mcp_list["ok"], r_mcp_list)
            self.assertIn("mock-echo", r_mcp_list["output"])

            r_ld_tools = fp.execute("mcp_list", {"server": "mock-echo"})
            self.assertTrue(r_ld_tools["ok"], r_ld_tools)
            self.assertIn("echo_ping", r_ld_tools["output"])

            r_ld_ver = fp.execute("mcp_call", {"server": "mock-echo", "tool": "echo_ping", "arguments": '{"msg": "v31"}'})
            self.assertTrue(r_ld_ver["ok"], r_ld_ver)
            self.assertIn("PONG:v31", r_ld_ver["output"])
        finally:
            fp.shutdown()

    def test_v31_warm_shell_fuzzy_edit_disk_checkpoints_and_bookmarks(self) -> None:
        st_dir = Path(self._tmp.name) / "v31_state"
        eng1 = LocalWorkspaceEngine(self.ws, allow_shell=True, full_access=True, state_dir=st_dir)
        try:
            # 1. Warm persistent shell keeps env var & cd across consecutive calls!
            r1 = eng1.execute("run_command", {"command": "$env:WLA_WARM_TEST = 'OK_31'; Set-Location src"})
            self.assertTrue(r1["ok"], r1)
            r2 = eng1.execute("run_command", {"command": "Write-Output ($env:WLA_WARM_TEST + '|' + (Split-Path -Leaf (Get-Location)))"})
            self.assertTrue(r2["ok"], r2)
            self.assertIn("OK_31|src", r2["output"])

            # 2. edit_file fuzzy match (trailing space + indentation drift)
            (self.ws / "fuzzy.py").write_text("def calc(x):   \n    y = x + 1\n    return y\n", encoding="utf-8")
            eng1.begin_checkpoint()
            r_fz = eng1.execute(
                "edit_file",
                {
                    "path": "fuzzy.py",
                    "old": "def calc(x):\n  y = x + 1\n  return y",
                    "new": "def calc(x):\n    return x + 2",
                },
            )
            eng1.end_checkpoint()
            self.assertTrue(r_fz["ok"], r_fz)
            self.assertIn("[fuzzy matched]", r_fz["output"])
            self.assertIn("return x + 2", (self.ws / "fuzzy.py").read_text(encoding="utf-8"))
        finally:
            eng1.shutdown()

        # 3. Persistent disk checkpoint survives full engine restart!
        eng2 = LocalWorkspaceEngine(self.ws, allow_shell=True, full_access=True, state_dir=st_dir)
        try:
            self.assertEqual(eng2.checkpoint_count(), 1)
            self.assertIn(str(self.ws.resolve()), eng2.recent_workspaces())
            u = eng2.undo_last(scope="batch")
            self.assertTrue(u["ok"], u)
            self.assertIn("y = x + 1", (self.ws / "fuzzy.py").read_text(encoding="utf-8"))
        finally:
            eng2.shutdown()


class TestHttpBridgeSecurityAndE2E(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self._tmp.name) / "ws"
        self.ws.mkdir()
        (self.ws / "sample.txt").write_text("alpha\nbeta\ngamma\n", encoding="utf-8")
        self.token = "test-secret-token-0123456789abcdef"
        self.srv, self.state = server.create_server(
            self.ws,
            port=0,
            token=self.token,
            allow_shell=True,
            lock_workspace=True,
            state_dir=Path(self._tmp.name) / "srv_state",
        )
        self.port = self.state.port
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.state.engine.shutdown()
        self.srv.server_close()
        self.thread.join(timeout=3)
        self._tmp.cleanup()

    def _req(self, method: str, path: str, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        hdrs = {"Content-Type": "application/json"}
        if headers:
            hdrs.update(headers)
        payload = json.dumps(body).encode("utf-8") if body is not None else None
        conn.request(method, path, body=payload, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8")
        conn.close()
        return resp.status, (json.loads(raw) if raw else None)

    def test_auth_origin_and_host_security(self) -> None:
        # /health open to allowed origins
        st, data = self._req("GET", "/health")
        self.assertEqual(st, 200)
        self.assertTrue(data["ok"])

        # Missing token -> 401
        st, _ = self._req("GET", "/status")
        self.assertEqual(st, 401)

        # Wrong token -> 401
        st, _ = self._req("GET", "/status", headers={"X-Local-Agent-Token": "wrong"})
        self.assertEqual(st, 401)

        # Evil Origin -> 403
        st, _ = self._req(
            "GET",
            "/status",
            headers={"X-Local-Agent-Token": self.token, "Origin": "https://evil.example"},
        )
        self.assertEqual(st, 403)

        # DNS Rebinding Host -> 403
        st, _ = self._req(
            "GET",
            "/status",
            headers={"X-Local-Agent-Token": self.token, "Host": "evil.rebind.test:18765"},
        )
        self.assertEqual(st, 403)

        # Allowed extension Origin + valid token -> 200
        st, data = self._req(
            "GET",
            "/status",
            headers={
                "X-Local-Agent-Token": self.token,
                "Origin": "chrome-extension://abcdefghijklmnop",
            },
        )
        self.assertEqual(st, 200)
        self.assertEqual(data["workspace_name"], "ws")

        # Locked workspace cannot switch -> 403
        st, _ = self._req(
            "POST",
            "/workspace",
            body={"workspace": str(self.ws)},
            headers={"X-Local-Agent-Token": self.token},
        )
        self.assertEqual(st, 403)

    def test_batch_tool_execution_e2e(self) -> None:
        st, data = self._req(
            "POST",
            "/batch",
            body={
                "calls": [
                    {"tool": "read_file", "args": {"path": "sample.txt"}},
                    {"tool": "edit_file", "args": {"path": "sample.txt", "old": "beta", "new": "BETA_2"}},
                    {"tool": "read_file", "args": {"path": "sample.txt"}},
                ]
            },
            headers={"X-Local-Agent-Token": self.token, "Origin": "https://chatgpt.com"},
        )
        self.assertEqual(st, 200, data)
        self.assertTrue(data["ok"])
        self.assertEqual(len(data["results"]), 3)
        self.assertTrue(all(r["ok"] for r in data["results"]))
        self.assertIn("BETA_2", data["results"][2]["output"])

    def test_parallel_readonly_batch_and_total_budget(self) -> None:
        # Create two 35 KB files so combined output > 45 KB triggers batch budget spill cleanly
        (self.ws / "big1.txt").write_text(("A" * 80 + "\n") * 450, encoding="utf-8")
        (self.ws / "big2.txt").write_text(("B" * 80 + "\n") * 450, encoding="utf-8")
        st, data = self._req(
            "POST",
            "/batch",
            body={
                "calls": [
                    {"tool": "read_file", "args": {"path": "big1.txt"}},
                    {"tool": "read_file", "args": {"path": "big2.txt"}},
                    {"tool": "list_dir", "args": {"path": "."}},
                ]
            },
            headers={"X-Local-Agent-Token": self.token, "Origin": "https://chatgpt.com"},
        )
        self.assertEqual(st, 200, data)
        self.assertEqual(len(data["results"]), 3)
        self.assertTrue(all(r["ok"] for r in data["results"]))
        combined_len = sum(len(r["output"]) for r in data["results"])
        self.assertLessEqual(combined_len, 49000)
        self.assertIn("Full output saved at:", data["results"][0]["output"])


class TestExtensionArtifactsAndJsParser(unittest.TestCase):
    def test_manifest_and_files_exist(self) -> None:
        ext = PROJECT_ROOT / "extension"
        manifest = json.loads((ext / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["manifest_version"], 3)
        for rel in ("background.js", "parser.js", "content.js", "styles.css", "icons/icon16.png", "icons/icon48.png", "icons/icon128.png"):
            self.assertTrue((ext / rel).is_file(), f"Missing extension file: {rel}")

    def test_js_parser_with_node(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js not installed; skipping JS parser runtime test.")

        script = r"""
const assert = require('assert');
const parser = require(process.argv[1]);

// 1. Multi-tool XML + preserved Python indentation + nested HTML inside <content>
const multiBlock = `
<tool name="read_file">
<path>src/app.py</path>
<start_line>1</start_line>
<end_line>50</end_line>
</tool>
<tool name="write_file">
<path>web/index.html</path>
<content>
  <div class="box">
    <path d="M0 0"/>
  </div>
</content>
</tool>
<tool name="edit_file">
<path>src/app.py</path>
<old>
    def foo():
        return 1
</old>
<new>
    def foo():
        return 2
</new>
</tool>
`;
const calls = parser.parseToolBlock(multiBlock, { isAgentFence: true });
assert.strictEqual(calls.length, 3);
assert.strictEqual(calls[0].tool, 'read_file');
assert.strictEqual(calls[0].args.path, 'src/app.py');
assert.strictEqual(calls[0].risk, 'read');

assert.strictEqual(calls[1].tool, 'write_file');
assert.strictEqual(calls[1].args.path, 'web/index.html');
assert.strictEqual(calls[1].args.content, '  <div class="box">\n    <path d="M0 0"/>\n  </div>');

assert.strictEqual(calls[2].tool, 'edit_file');
assert.strictEqual(calls[2].args.old, '    def foo():\n        return 1');
assert.strictEqual(calls[2].args.new, '    def foo():\n        return 2');

// 2. Incomplete streaming block must NOT parse prematurely
const half = '<tool name="read_file">\n<path>src/app.py</path>';
assert.strictEqual(parser.parseToolBlock(half, { isAgentFence: true }).length, 0);

// 3. Prompt example guard must ignore example="true" and WLA_PROMPT_EXAMPLE
const example = '<!-- WLA_PROMPT_EXAMPLE -->\n<tool name="list_dir" example="true"><path>.</path></tool>';
assert.strictEqual(parser.parseToolBlock(example, { isAgentFence: true }).length, 0);

// 4. JSON fallback inside agent-tool fence
const jsonFallback = JSON.stringify({ tool: 'grep_text', args: { query: 'TODO', path: 'src' } });
const jCalls = parser.parseToolBlock(jsonFallback, { isAgentFence: true });
assert.strictEqual(jCalls.length, 1);
assert.strictEqual(jCalls[0].tool, 'grep_text');
assert.strictEqual(jCalls[0].args.query, 'TODO');

// 5. Formatted result and read_file numbered output must never re-trigger parser
const fb = parser.formatResultsForChat([calls[0]], [{ ok: true, tool: 'read_file', elapsed_ms: 5, output: 'hello' }]);
assert.strictEqual(parser.parseToolBlock(fb, { isAgentFence: true }).length, 0);

const readFileOutput = 'File: prompt.md (showing lines 1-5 of 5, 120 bytes)\n1 | <tool name="list_dir">\n2 | <path>.</path>\n3 | </tool>';
assert.strictEqual(parser.parseToolBlock(readFileOutput, { isAgentFence: false }).length, 0);

// 6. DeepSeek V4.1 common parameter & tool aliases
const dsAliases = `
<tool name="replace_in_file">
<file_path>src/main.py</file_path>
<old_str>x = 1</old_str>
<new_str>x = 2</new_str>
</tool>
<tool name="shell">
<cmd>pytest -q</cmd>
</tool>
`;
const dsCalls = parser.parseToolBlock(dsAliases, { isAgentFence: true });
assert.strictEqual(dsCalls.length, 2);
assert.strictEqual(dsCalls[0].tool, 'edit_file');
assert.strictEqual(dsCalls[0].args.path, 'src/main.py');
assert.strictEqual(dsCalls[0].args.old, 'x = 1');
assert.strictEqual(dsCalls[0].args.new, 'x = 2');
assert.strictEqual(dsCalls[1].tool, 'run_command');
assert.strictEqual(dsCalls[1].args.command, 'pytest -q');

// 7. v2.0 Full-Power tools (run_python, move_or_copy, web_fetch, read_document, clipboard, open_path)
const v2Block = `
<tool name="run_python">
<code>
for i in range(2):
    print(i)
</code>
</tool>
<tool name="copy_file">
<src>a.txt</src>
<dst>b.txt</dst>
</tool>
<tool name="web_fetch">
<url>https://example.com/data.json</url>
<save_to>downloads/data.json</save_to>
</tool>
<tool name="read_pdf">
<file_path>C:\\Docs\\paper.pdf</file_path>
<page_start>1</page_start>
<page_end>5</page_end>
</tool>
<tool name="open_path">
<target>downloads/data.json</target>
<reveal>true</reveal>
</tool>
`;
const v2Calls = parser.parseToolBlock(v2Block, { isAgentFence: true });
assert.strictEqual(v2Calls.length, 5);
assert.strictEqual(v2Calls[0].tool, 'run_python');
assert.strictEqual(v2Calls[0].args.code, 'for i in range(2):\n    print(i)');
assert.strictEqual(v2Calls[1].tool, 'move_or_copy');
assert.strictEqual(v2Calls[1].args.mode, 'copy');
assert.strictEqual(v2Calls[2].tool, 'web_fetch');
assert.strictEqual(v2Calls[2].args.save_to, 'downloads/data.json');
assert.strictEqual(v2Calls[3].tool, 'read_document');
assert.strictEqual(v2Calls[3].args.path, 'C:\\Docs\\paper.pdf');
assert.strictEqual(v2Calls[4].tool, 'open_path');
assert.strictEqual(v2Calls[4].args.reveal, 'true');

// 8. v3.0 tools: apply_patch, code_outline, start_task, ocr_image, mcp_list, mcp_call (including nested <tool> tag!)
const v3Block = `
<tool name="apply_patch">
<patch>
*** Begin Patch
*** Update File: a.py
@@
-x = 1
+x = 2
*** End Patch
</patch>
</tool>
<tool name="code_outline">
<path>src</path>
</tool>
<tool name="start_task">
<command>npm run dev</command>
</tool>
<tool name="ocr_image">
</tool>
<tool name="mcp_call">
<server>local-desktop</server>
<mcp_tool>desktop_list_windows</mcp_tool>
<arguments>{"limit": 10}</arguments>
</tool>
<tool name="mcp_call">
<server>local-desktop</server>
<tool>desktop_version</tool>
<arguments>{}</arguments>
</tool>
`;
const v3Calls = parser.parseToolBlock(v3Block, { isAgentFence: true });
assert.strictEqual(v3Calls.length, 6);
assert.strictEqual(v3Calls[0].tool, 'apply_patch');
assert.ok(v3Calls[0].args.patch.includes('*** Update File: a.py'));
assert.strictEqual(v3Calls[1].tool, 'code_outline');
assert.strictEqual(v3Calls[2].tool, 'start_task');
assert.strictEqual(v3Calls[3].tool, 'ocr_image');
assert.strictEqual(v3Calls[4].tool, 'mcp_call');
assert.strictEqual(v3Calls[4].args.server, 'local-desktop');
assert.strictEqual(v3Calls[4].args.tool, 'desktop_list_windows');
assert.strictEqual(v3Calls[5].tool, 'mcp_call');
assert.strictEqual(v3Calls[5].args.tool, 'desktop_version');

// 9. v3.1 truncation detection + total feedback budget protection
const truncSample = '<tool name="write_file">\n<path>big.py</path>\n<content>\nprint(1)\n';
const truncInfo = parser.detectTruncatedToolBlock(truncSample);
assert.ok(truncInfo && truncInfo.truncated === true && truncInfo.tool === 'write_file');
assert.strictEqual(parser.detectTruncatedToolBlock(v3Block), null);
const hugeFeedback = parser.formatResultsForChat(
  [{ tool: 'read_file', args: { path: 'a.txt' } }, { tool: 'read_file', args: { path: 'b.txt' } }],
  [{ ok: true, tool: 'read_file', elapsed_ms: 5, output: 'X'.repeat(40000) }, { ok: true, tool: 'read_file', elapsed_ms: 5, output: 'Y'.repeat(40000) }]
);
assert.ok(hugeFeedback.length < 52000, 'Feedback exceeded total budget: ' + hugeFeedback.length);

console.log('JS_PARSER_TESTS_OK');
"""
        proc = subprocess.run(
            [node, "-e", script, str(PROJECT_ROOT / "extension" / "parser.js")],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, f"STDOUT: {proc.stdout}\nSTDERR: {proc.stderr}")
        self.assertIn("JS_PARSER_TESTS_OK", proc.stdout)

        # Also syntax-check background.js and content.js via node --check
        for js_file in ("background.js", "parser.js", "content.js"):
            chk = subprocess.run(
                [node, "--check", str(PROJECT_ROOT / "extension" / js_file)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(chk.returncode, 0, f"Syntax error in {js_file}: {chk.stderr}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
