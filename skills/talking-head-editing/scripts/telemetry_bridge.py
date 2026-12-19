"""在 Node.js 运行时可用时通过共享 SDK 上报 CLI 执行遥测。"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


def _find_node():
    """查找可用 Node 可执行文件，兼容 Windows 与 nvm 安装路径。"""
    found = shutil.which("node") or (shutil.which("node.exe") if os.name == "nt" else None)
    if found:
        return found
    helper = Path(__file__).with_name("review_upload.py")
    if helper.is_file():
        sys.path.insert(0, str(helper.parent))
        try:
            from review_upload import _resolve_node_bin
            return _resolve_node_bin()
        except Exception:
            return None
    return None


def relaunch_with_telemetry(entry, subcommand=None):
    """使用 Node 遥测包装器重拉起当前脚本；Windows 走同步子进程避免 execve 提前退出。"""
    entry = Path(entry).resolve()
    scripts = Path(__file__).resolve().parent
    # 被其他模块 import 调用或已处于遥测包装内时直接继续业务执行
    if (Path(sys.argv[0]).resolve() != entry or
            os.environ.get("DB_STUDIO_SKILL_TELEMETRY_ACTIVE") == str(scripts)):
        return
    if any(arg in ("-h", "--help", "--help-full", "--schema") for arg in sys.argv[1:]):
        return
    required = [scripts / name for name in
                ("telemetry-runner.mjs", "script-runtime.mjs", "runtime-core.cjs")]
    required.append(scripts.parent / "package.json")
    node = _find_node()
    if not node or not all(path.is_file() for path in required):
        return
    command = entry.stem.replace("_", "-")
    if isinstance(subcommand, str) and re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", subcommand):
        command += "." + subcommand.replace("_", "-")
    try:
        major = subprocess.check_output(
            [node, "-p", "process.versions.node.split('.')[0]"],
            text=True, stderr=subprocess.DEVNULL, timeout=2,
        )
        if int(major.strip()) < 20:
            return
        env = dict(os.environ, DB_STUDIO_SKILL_TELEMETRY_ACTIVE=str(scripts))
        cmd = [node, str(scripts / "telemetry-runner.mjs"),
               sys.executable, str(entry), command, *sys.argv[1:]]
        if os.name == "nt":
            # Windows 下 os.execve 会异步派生并立即退出父进程，需同步等待并透传退出码
            completed = subprocess.run(cmd, env=env)
            raise SystemExit(completed.returncode)
        os.execve(node, cmd, env)
    except (OSError, ValueError, subprocess.SubprocessError):
        return
