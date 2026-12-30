"""Interactive foreground launcher. No browser automation or stored API keys."""
from getpass import getpass
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from healthm_probe import connect
from healthm import DB

ROOT = Path(__file__).resolve().parent
PRIVATE = ROOT / ".bridge"
CLIENT = PRIVATE / "tunnel-client"
COMMAND = f"{PRIVATE}/venv/bin/python {ROOT}/healthm_mcp.py"


def runtime_key():
    """Keep credentials out of argv, files and unrelated child environments."""
    dedicated = os.environ.pop("CONTROL_PLANE_API_KEY", "").strip()
    fallback = os.environ.pop("OPENAI_API_KEY", "").strip()
    key = dedicated or fallback
    if not key:
        if not sys.stdin.isatty():
            raise SystemExit("Mac 进程没有运行密钥。请在 Mac 上双击「启动 HealthM.command」。")
        print("https://platform.openai.com/settings/organization/api-keys")
        key = getpass("仅限 Tunnels Read + Use 的运行密钥（隐藏输入，不存盘）> ").strip()
    if not key.startswith("sk-") or key.startswith("sk-admin") or any(c.isspace() for c in key):
        raise SystemExit("需要专用运行密钥，不能使用管理员密钥。")
    return key


def launch():
    os.umask(0o077)
    os.chdir(ROOT)
    if not re.fullmatch(r"[a-zA-Z0-9_./-]+", str(ROOT)):
        raise SystemExit("安装路径含空格或特殊字符，请核对 HealthM 所在目录。")
    connect(DB).close()
    print("HealthM · 仅限自己独享的个人账号、个人组织和私人隧道。")
    print("能使用该隧道的账号可读写本人健康记录。请勿使用团队工作区或共享插件。")
    pinned = PRIVATE / "tunnel-id"
    if pinned.is_file():
        tunnel = pinned.read_text(encoding="utf-8").strip()
        print(f"已选择 HealthM 专用隧道（尾号 {tunnel[-6:]}）。")
    else:
        if not sys.stdin.isatty():
            raise SystemExit("未配置 HealthM 隧道编号。")
        print("https://platform.openai.com/settings/organization/tunnels")
        tunnel = getpass("专用 Tunnel ID（隐藏输入）> ").strip()
    if not re.fullmatch(r"tunnel_[A-Za-z0-9_-]{8,128}", tunnel):
        raise SystemExit("请输入 tunnel_ 开头的隧道编号。")
    key = runtime_key()
    env = {k: v for k, v in os.environ.items() if k.upper() in
           {"PATH", "HOME", "LANG", "TMPDIR", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "USER"}}
    env["CONTROL_PLANE_API_KEY"] = key
    env["NO_PROXY"] = "127.0.0.1,localhost," + env.get("NO_PROXY", "")
    with TemporaryDirectory(dir=PRIVATE) as temp:
        profile = ["--profile-dir", temp, "--profile", "healthm"]
        subprocess.run([CLIENT, "init", *profile, "--sample", "sample_mcp_stdio_local",
                        "--tunnel-id", tunnel, "--mcp-command", COMMAND,
                        "--health-listen-addr", "127.0.0.1:0"], check=True, stdout=subprocess.DEVNULL)
        flags = [*profile, "--mcp.stdio-send-initialized-notification"]
        print("检查隧道配置和权限…")
        result = subprocess.run([CLIENT, "doctor", *flags, "--json", "--explain"],
                                env=env, capture_output=True, timeout=90)
        if result.returncode:
            try:
                failed = json.loads(result.stdout)["failed_checks"]
            except (ValueError, KeyError):
                failed = []
            details = ", ".join(k for k in failed if re.fullmatch(r"[a-z_]+", k))
            raise SystemExit(f"自检未通过 {details}。请检查网络、隧道所属组织及运行密钥权限。")
        url_file = Path(temp) / "health"
        proc = subprocess.Popen([CLIENT, "run", *flags, "--health.url-file", str(url_file),
                                 "--log.level", "warn"], env=env, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        env.pop("CONTROL_PLANE_API_KEY")
        del key
        try:
            deadline = monotonic() + 95
            while proc.poll() is None and monotonic() < deadline:
                if url_file.exists() and subprocess.run(
                    [CLIENT, "health", "--url-file", url_file, "--require-control-plane-poll"],
                    capture_output=True, timeout=10, env=env
                ).returncode == 0:
                    break
                sleep(1)
            else:
                raise SystemExit("未确认隧道轮询，请核对网络、隧道 ID 与运行权限。")
            print("隧道已连上 OpenAI。请保持这个窗口打开，按 Control+C 可断开。")
            print("首次连接请按 CHATGPT.md 配置个人插件 HealthM，已连接无需重复创建。")
            print("手机打开 HealthM，选 @HealthM，发送「调用 healthm_ping，返回原始回执」。")
            print("请核对手机回执和下面的新回执。隧道连通不代表手机已接通。", flush=True)
            receipt = PRIVATE / "last-check"
            previous = receipt.read_text() if receipt.exists() else ""
            while proc.poll() is None:
                sleep(1)
                if receipt.exists():
                    current = receipt.read_text()
                    if previous != current:
                        print("Mac 回执", current.strip(), flush=True)
                        previous = current
            raise SystemExit("隧道已停止。")
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


if __name__ == "__main__":
    try:
        launch()
    except (EOFError, KeyboardInterrupt):
        print("\n已停止。")
    except (OSError, subprocess.SubprocessError):
        raise SystemExit("连接未完成。请检查本地组件、权限、网络及运行密钥。") from None
