"""Build a temporary MySQL instance, run integration tests, then shut it down."""
import json
import os
from pathlib import Path
import socket
import shutil
import subprocess
import sys
import tempfile
import time

def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        return sock.getsockname()[1]

if __name__=="__main__":
    if "--child" in sys.argv:
        import unittest
        unittest.main(module="tests.test_workflows",argv=[sys.argv[0],"-v"])
    else:
        from db.start import executable,HIDDEN
        temporary=Path(tempfile.mkdtemp(prefix="garden-integration-")).resolve()
        port=free_port()
        env={**os.environ,"GARDEN_RUNTIME":str(temporary),"GARDEN_DB_PORT":str(port)}
        try:
            subprocess.run([sys.executable,"-X","utf8","-m","db.start"],env=env,check=True)
            subprocess.run([sys.executable,"-X","utf8","-m","tests.verify","--child"],env=env,check=True)
        finally:
            credential_file=temporary/"private.json"
            log=temporary/"mysql.log"
            if credential_file.is_file() and log.is_file():
                config=json.loads(credential_file.read_text("utf-8"))
                subprocess.run([executable("mysqladmin"),"--no-defaults","-h127.0.0.1","-P"+str(port),"-uroot","shutdown"],
                    env={**env,"MYSQL_PWD":config["root"]},creationflags=HIDDEN,capture_output=True,timeout=40)
                for _ in range(120):
                    if "Shutdown complete" in log.read_text("utf-8",errors="replace"):
                        break
                    time.sleep(.25)
                else:
                    raise RuntimeError("测试数据库尚未确认退出，保留临时目录："+str(temporary))
            if temporary.parent != Path(tempfile.gettempdir()).resolve() or not temporary.name.startswith("garden-integration-"):
                raise RuntimeError("临时实例目录校验失败。")
            shutil.rmtree(temporary)
