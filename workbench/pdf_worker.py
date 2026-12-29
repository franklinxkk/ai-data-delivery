"""One-shot PDF reader. Only the child loads pypdf or applies OS resource limits."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys


MEMORY_BYTES = 512 * 1024 * 1024
MAX_REPLY_BYTES = 16 * 1024 * 1024
MAX_PAGES = 2000
TIMEOUT_SECONDS = 20


def _limit_memory():
    if sys.platform != "win32":
        import resource
        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        # Never relax a stricter inherited limit.
        limit = min(n for n in (soft, hard, MEMORY_BYTES) if n != resource.RLIM_INFINITY)
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
        return

    import ctypes as ct
    from ctypes.wintypes import BOOL, DWORD, HANDLE

    class BasicLimits(ct.Structure):
        _fields_ = [("cpu", ct.c_int64), ("job_cpu", ct.c_int64), ("flags", DWORD),
                    ("min_ws", ct.c_size_t), ("max_ws", ct.c_size_t), ("active", DWORD),
                    ("affinity", ct.c_size_t), ("priority", DWORD), ("scheduling", DWORD)]

    class ExtendedLimits(ct.Structure):
        _fields_ = [("basic", BasicLimits), ("io_counters", ct.c_uint64 * 6),
                    ("process_memory", ct.c_size_t), ("job_memory", ct.c_size_t),
                    ("peak_process", ct.c_size_t), ("peak_job", ct.c_size_t)]

    kernel = ct.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateJobObjectW
    create.argtypes, create.restype = [ct.c_void_p, ct.c_wchar_p], HANDLE
    configure = kernel.SetInformationJobObject
    configure.argtypes, configure.restype = [HANDLE, ct.c_int, ct.c_void_p, DWORD], BOOL
    assign = kernel.AssignProcessToJobObject
    assign.argtypes, assign.restype = [HANDLE, HANDLE], BOOL
    kernel.GetCurrentProcess.restype = HANDLE
    limits = ExtendedLimits()
    limits.basic.flags = 0x100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
    limits.process_memory = MEMORY_BYTES
    # The child keeps this private, unnamed job open for its entire lifetime.
    job = create(None, None)
    if not (job and configure(job, 9, ct.byref(limits), ct.sizeof(limits))
            and assign(job, kernel.GetCurrentProcess())):
        raise ct.WinError(ct.get_last_error())


def _read(content):
    try:
        import pypdf
        version = tuple(int(n) for n in pypdf.__version__.split("."))
    except (ImportError, AttributeError, ValueError):
        version = ()
    if version < (7, 4, 2):
        return {"convert": "PDF 解析依赖缺失或版本过旧，请在同一虚拟环境安装 requirements.txt 或改用文本。"}
    reader = pypdf.PdfReader(io.BytesIO(content), strict=False)
    if reader.is_encrypted:
        return {"convert": "PDF 已加密，请提供可读取的副本或文字。不会尝试密码或外部转换。"}
    if len(reader.pages) > MAX_PAGES:
        return {"error": f"PDF 超过 {MAX_PAGES} 页，请拆分后重试。"}
    pages = []
    for number, page in enumerate(reader.pages, 1):
        try:
            stream = page.get_contents()
            if stream is not None and len(stream.get_data()) > 16 * 1024 * 1024:
                return {"error": f"PDF 第 {number} 页展开内容超过 16 MiB，请拆分或提供文字。"}
            pages.append(page.extract_text(extraction_mode="layout", layout_mode_strip_rotated=False) or "")
        except MemoryError:
            raise
        except Exception:
            return {"error": f"PDF 第 {number} 页读取失败，请检查文件或提供文字。"}
    return {"pages": pages}


def _main():
    try:
        _limit_memory()
    except Exception:
        return 10
    try:
        limit = 32 * 1024 * 1024
        data = sys.stdin.buffer.read(limit + 1)
        if not 0 < len(data) <= limit:
            return 11
        payload = json.dumps(_read(data), ensure_ascii=False).encode("utf-8")
        if len(payload) > MAX_REPLY_BYTES:
            return 12
        sys.stdout.buffer.write(payload)
    except MemoryError:
        return 13
    except Exception:
        return 14
    return 0


def read_pages(content):
    """Run a fixed local executable and script without inheriting host secrets."""
    env = {"SystemRoot": os.environ["SystemRoot"]} if os.name == "nt" else {}
    try:
        process = subprocess.run(
            [sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).resolve())],
            input=content, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=TIMEOUT_SECONDS, env=env,
        )
    except subprocess.TimeoutExpired:
        return {"error": f"PDF 解析超过 {TIMEOUT_SECONDS} 秒，已停止。请拆分或提供文字。"}
    except OSError:
        return {"error": "无法启动 PDF 解析进程，请核对本地 Python 执行权限或提供文字。"}
    if process.returncode:
        return {"error": {
            10: "当前系统无法设置 PDF 进程内存限制，已停止。请提供文字副本。",
            11: "PDF 为空或超过 32 MiB，请检查或拆分后重试。",
            12: "PDF 提取结果超过 16 MiB，请拆分或提供文字。",
            13: "PDF 提取时内存不足，已停止。请拆分或提供文字。",
            14: "PDF 文件无法读取，请检查文件或另存后重试。",
        }.get(process.returncode, "PDF 解析进程异常退出，请检查文件或提供文字。")}
    if len(process.stdout) <= MAX_REPLY_BYTES:
        try:
            reply = json.loads(process.stdout)
            if isinstance(reply, dict) and len(reply) == 1:
                for key in ("error", "convert"):
                    if isinstance(reply.get(key), str) and reply[key]:
                        return reply
                pages = reply.get("pages")
                if (isinstance(pages, list) and len(pages) <= MAX_PAGES
                        and all(isinstance(text, str) for text in pages)):
                    return reply
        except (ValueError, RecursionError):
            pass
    return {"error": "PDF 解析结果无效，请检查安装或提供文字。"}


if __name__ == "__main__":
    raise SystemExit(_main())
