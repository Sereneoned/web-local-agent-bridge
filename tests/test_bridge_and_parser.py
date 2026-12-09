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
            "def greet(name):\n    return f'Hello, {name}!'\n\nprint(greet('WebAgent'))\n",
            encoding="utf-8",
        )
        (self.ws / "notes_zh.txt").write_bytes("第一行\r\n第二行\r\n第三行\r\n".encode("utf-8"))
        self.engine = LocalWorkspaceEngine(self.ws, allow_shell=True)

    def tearDown(self) -> None:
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
        r_cmd = self.engine.execute("run_command", {"command": 'python -c "print(\'你好LocalAgent\')"'})
        self.assertTrue(r_cmd["ok"], r_cmd)
        self.assertIn("Exit code: 0", r_cmd["output"])
        self.assertIn("你好LocalAgent", r_cmd["output"])

        locked = LocalWorkspaceEngine(self.ws, allow_shell=False)
        r_denied = locked.execute("run_command", {"command": "echo hi"})
        self.assertFalse(r_denied["ok"])
        self.assertIn("disabled", r_denied["error"])

    def test_v2_full_power_tools_and_seatbelts(self) -> None:
        fp = LocalWorkspaceEngine(self.ws, allow_shell=True, full_access=True)

        # Full-access can read outside workspace
        r_out = fp.execute("read_file", {"path": str(self.outside)})
        self.assertTrue(r_out["ok"], r_out)
        self.assertIn("TOP SECRET", r_out["output"])

        # OS-critical seatbelt still blocks writing into C:\Windows even in full_access mode
        r_sys = fp.execute("write_file", {"path": r"C:\Windows\System32\vla_should_block.txt", "content": "x"})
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
        d.add_paragraph("Web AI Full Power DOCX")
        d.save(str(self.ws / "demo.docx"))
        self.assertIn("Web AI Full Power DOCX", fp.execute("read_document", {"path": "demo.docx"})["output"])

        wb = openpyxl.Workbook()
        wb.active.append(["Name", "Score"])
        wb.active.append(["DeepSeek", 99])
        wb.save(str(self.ws / "demo.xlsx"))
        r_xlsx = fp.execute("read_document", {"path": "demo.xlsx"})
        self.assertTrue(r_xlsx["ok"], r_xlsx)
        self.assertIn("DeepSeek | 99", r_xlsx["output"])

        prs = Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[0])
        slide.shapes.title.text = "Web AI Slide Title"
        prs.save(str(self.ws / "demo.pptx"))
        self.assertIn("Web AI Slide Title", fp.execute("read_document", {"path": "demo.pptx"})["output"])

        with zipfile.ZipFile(self.ws / "demo.zip", "w") as zf:
            zf.writestr("inside.txt", "hello")
        self.assertIn("inside.txt", fp.execute("read_document", {"path": "demo.zip"})["output"])

        # system_info summary & disks
        r_sysinfo = fp.execute("system_info", {"scope": "summary"})
        self.assertTrue(r_sysinfo["ok"], r_sysinfo)
        self.assertIn("FULL-ACCESS", r_sysinfo["output"])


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
        )
        self.port = self.state.port
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.srv.shutdown()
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
