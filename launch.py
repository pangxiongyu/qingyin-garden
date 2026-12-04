"""Start the local course demonstration without changing an existing MySQL service."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from urllib.request import urlopen
import webbrowser

ROOT = Path(__file__).resolve().parent


def interpreter():
    if all(importlib.util.find_spec(m) for m in ("flask", "pymysql", "cryptography", "bcrypt")):
        return sys.executable
    env = ROOT / ".venv"
    py = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not py.exists():
        subprocess.run([sys.executable, "-m", "venv", str(env)], check=True)
    imports = subprocess.run([str(py), "-c", "import flask, pymysql, cryptography, bcrypt"], capture_output=True)
    if imports.returncode:
        subprocess.run([str(py), "-m", "pip", "install", "-r", str(ROOT / "requirements.txt")], check=True)
    return str(py)


def ready(url, service):
    try:
        with urlopen(url + "/api/health", timeout=1.5) as response:
            data = json.load(response)
        return data == {"service": service, "ready": True}
    except (OSError, ValueError):
        return False


def main():
    parser = argparse.ArgumentParser(description="启动青荫本地演示系统")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    parser.add_argument("--simple-data", action="store_true", help="打开使用少量样例的独立工作台")
    parser.add_argument("--port", type=int)
    args = parser.parse_args()
    os.chdir(ROOT)
    port = args.port or (8768 if args.simple_data else 8767)
    service = "urban-garden-simple" if args.simple_data else "urban-garden"
    environment = {**os.environ, "GARDEN_SIMPLE_DATA": "1" if args.simple_data else "0"}
    url = f"http://127.0.0.1:{port}"
    home_url = url + "/"
    if ready(url, service):
        print("青荫首页", home_url)
        if not args.no_browser:
            webbrowser.open(home_url)
        return
    with socket.socket() as sock:
        sock.settimeout(1)
        if sock.connect_ex(("127.0.0.1", port)) == 0:
            parser.exit(1, f"端口 {port} 已有其他服务或青荫实例。请用 --port 指定其他端口。\n")
    py = interpreter()
    subprocess.run([py, "-m", "db.start"], check=True, cwd=ROOT, env=environment)
    process = subprocess.Popen([py, "-m", "server", "--port", str(port)], cwd=ROOT, env=environment)
    try:
        for _ in range(80):
            if process.poll() is not None:
                sys.exit(process.returncode)
            if ready(url, service):
                print("打开青荫首页", home_url, flush=True)
                if not args.no_browser:
                    webbrowser.open(home_url)
                break
            time.sleep(.25)
        else:
            raise RuntimeError("工作台未能启动。请检查控制台的数据库及端口错误。")
        process.wait()
    except KeyboardInterrupt:
        pass
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait()


if __name__ == "__main__":
    main()
