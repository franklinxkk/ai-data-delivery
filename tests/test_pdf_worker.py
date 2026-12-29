"""PDF process boundary and replacement safety from the CLI and local editor."""
import base64
import http.client
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from workbench import pdf_worker
from workbench.knowledge_parsers import parse_material
from workbench.serve import ModelWorkspace, make_server


def chinese_pdf(text="车辆管理制度"):
    from pypdf import PdfWriter
    from pypdf.generic import ArrayObject, DecodedStreamObject, DictionaryObject, NameObject
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/Subtype"): NameObject("/CIDFontType0"),
                             NameObject("/BaseFont"): NameObject("/STSong-Light")})
    composite = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                  NameObject("/Subtype"): NameObject("/Type0"),
                                  NameObject("/BaseFont"): NameObject("/STSong-Light"),
                                  NameObject("/Encoding"): NameObject("/UniGB-UTF16-H"),
                                  NameObject("/DescendantFonts"): ArrayObject([writer._add_object(font)])})
    fonts = DictionaryObject({NameObject("/F1"): writer._add_object(composite)})
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): fonts})
    stream = DecodedStreamObject()
    stream.set_data(f"BT /F1 12 Tf 50 700 Td <{text.encode('utf-16-be').hex()}> Tj ET".encode("ascii"))
    page[NameObject("/Contents")] = writer._add_object(stream)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


class PdfWorkerTests(unittest.TestCase):
    def test_timeout_limits_and_invalid_reply_never_yield_fragments(self):
        valid = chinese_pdf()
        with patch.object(pdf_worker, "TIMEOUT_SECONDS", 0.0001):
            timeout = parse_material("规则.pdf", valid)
        self.assertEqual(timeout["status"], "failed")
        self.assertIn("秒", timeout["warnings"][0])
        for code, output in [(10, b""), (12, b""), (13, b""), (90, b""),
                             (0, b"bad"), (0, b'{"pages":[null]}'), (0, b'{"pages":[],"error":"bad"}')]:
            with self.subTest(code=code, output=output), patch.object(
                subprocess, "run", return_value=subprocess.CompletedProcess([], code, output)
            ) as run, patch.dict(os.environ, {"ONTOLOGY_TOKEN": "test-only"}):
                result = parse_material("规则.pdf", valid)
                self.assertEqual(result["status"], "failed")
                self.assertFalse(result["fragments"])
                self.assertNotIn("ONTOLOGY_TOKEN", run.call_args.kwargs["env"])
                run.reset_mock()
                self.assertEqual(parse_material("规则.txt", "中文".encode())["status"], "complete")
                run.assert_not_called()

    def test_old_dependency_and_page_failure_discard_partial_results(self):
        with patch("pypdf.__version__", "6.21.4"), patch("pypdf.PdfReader") as reader:
            self.assertIn("convert", pdf_worker._read(b"unused"))
            reader.assert_not_called()
        good, bad = Mock(), Mock()
        good.get_contents.return_value = bad.get_contents.return_value = None
        good.extract_text.return_value = "仅限二月"
        bad.extract_text.side_effect = ValueError
        with patch("pypdf.PdfReader", return_value=SimpleNamespace(is_encrypted=False, pages=[good, bad])):
            result = pdf_worker._read(b"unused")
            self.assertIn("第 2 页", result["error"])
            self.assertNotIn("pages", result)
            with patch.object(pdf_worker, "MAX_PAGES", 1):
                self.assertIn("超过 1 页", pdf_worker._read(b"unused")["error"])

    def test_unix_limit_never_relaxes_lower_inherited_cap(self):
        resource = Mock(RLIMIT_AS=1, RLIM_INFINITY=-1)
        for inherited, expected in [((-1, -1), pdf_worker.MEMORY_BYTES), ((125, 200), 125)]:
            with patch.dict(sys.modules, resource=resource), patch.object(sys, "platform", "linux"):
                resource.getrlimit.return_value = inherited
                pdf_worker._limit_memory()
                resource.setrlimit.assert_called_with(1, (expected, expected))

    def test_cli_and_http_keep_prior_revision_on_failure_then_recover(self):
        with tempfile.TemporaryDirectory(prefix="政策 审核 ") as temp:
            root = Path(temp)
            project = root / "模型"
            source = root / "规则.pdf"
            cli = Path(__file__).resolve().parents[1] / "scripts" / "knowledge.py"

            def run_cli(*args):
                return subprocess.run([sys.executable, "-B", "-X", "utf8", str(cli), "--project",
                                       str(project), *args], capture_output=True, cwd=root, timeout=35)

            source.write_bytes(chinese_pdf())
            initial = run_cli("import", "--file", str(source))
            self.assertEqual(initial.returncode, 0, initial.stderr)
            reply = json.loads(initial.stdout)["result"]["result"]
            self.assertEqual(reply["parsed"]["fragments"][0]["text"], "车辆管理制度")
            identity = reply["source_id"]
            before = ModelWorkspace(project).knowledge.state()
            source.write_bytes(b"not a pdf")
            failure = run_cli("--revision", "1", "import", "--file", str(source), "--source-id", identity)
            self.assertEqual(failure.returncode, 2)
            self.assertIn("PDF 未导入", json.loads(failure.stdout)["error"])
            workspace = ModelWorkspace(project)
            self.assertEqual(workspace.knowledge.state()["sources"], before["sources"])
            server = make_server(workspace)
            thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.025})
            thread.start()
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=30)
            try:
                conn.request("GET", "/")
                token = re.search(r'name="session-token" content="([^"]+)"',
                                  conn.getresponse().read().decode()).group(1)
                headers = {"X-Workbench-Token": token, "Content-Type": "application/json"}

                def update(data, operation):
                    request = dict(operation_id=operation, revision=1, filename=source.name,
                                   source_id=identity, content_base64=base64.b64encode(data).decode())
                    conn.request("POST", "/api/knowledge/import", json.dumps(request), headers)
                    response = conn.getresponse()
                    return response.status, json.loads(response.read())

                with patch.object(pdf_worker, "TIMEOUT_SECONDS", 0.0001):
                    status, fault = update(chinese_pdf(), "timeout")
                    self.assertEqual(status, 400, fault)
                    self.assertIn("秒", fault["error"])
                with patch.object(pdf_worker, "read_pages", return_value={"convert": "请提供文字。"}):
                    self.assertEqual(update(chinese_pdf(), "conversion")[0], 400)
                after = ModelWorkspace(project).knowledge.state()
                for key in ("revision", "sources", "batches"):
                    self.assertEqual(after[key], before[key])
                status, saved = update(chinese_pdf("车辆管理新制度"), "retry")
                self.assertEqual(status, 200, saved)
            finally:
                conn.close()
                server.shutdown()
                thread.join()
                server.server_close()
            history = ModelWorkspace(project).knowledge.state()["sources"][0]["revisions"]
            self.assertEqual([r["parsed"]["fragments"][0]["text"] for r in history],
                             ["车辆管理制度", "车辆管理新制度"])
