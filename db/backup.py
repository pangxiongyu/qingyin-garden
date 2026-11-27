"""Encrypted MySQL snapshots, binlog archiving and isolated restore verification."""
import argparse
from contextlib import contextmanager
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import tempfile
import time
import uuid

import pymysql
from cryptography.fernet import Fernet

from .core import DATABASE, RUNTIME, config, connect
from .start import HIDDEN, binaries, executable

STORE = RUNTIME / "backups"
MANIFEST = "manifest.json"
LOG_NAME = re.compile(r"garden-bin\.\d{6,}")
COORD = re.compile(rb"(?:SOURCE|MASTER)_LOG_FILE='([^']+)', (?:SOURCE|MASTER)_LOG_POS=(\d+)")


def now():
    return datetime.now().isoformat(timespec="seconds")


def snapshot_dir(name=None):
    if name:
        if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{6}", name):
            raise ValueError("快照编号无效。")
        return STORE / name
    existing = sorted(STORE.glob("*/" + MANIFEST))
    if not existing:
        raise ValueError("没有可用的全量快照，请先运行 full。")
    return existing[-1].parent


def archive_cipher():
    # The local recovery kit is kept out of both the archive and source repository.
    path = RUNTIME / "backup.key"
    if not path.exists():
        try:
            with path.open("xb") as stream:
                stream.write(Fernet.generate_key())
            if os.name != "nt":
                path.chmod(0o600)
        except FileExistsError:
            pass
    return Fernet(path.read_bytes())


def put(path, data):
    tmp = path.with_suffix(path.suffix + "." + uuid.uuid4().hex + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def write_manifest(folder, manifest):
    put(folder / MANIFEST, json.dumps(manifest, ensure_ascii=False, indent=2).encode())


def read_manifest(folder):
    return json.loads((folder / MANIFEST).read_text("utf-8"))


def mysql_command(name, args, *, port=None, password=None, data=None):
    args = [executable(name), "--no-defaults", "--host=127.0.0.1",
            "--port=" + str(port or config()["port"]), "--user=root", *args]
    return subprocess.run(args, input=data, stdout=subprocess.PIPE, check=True,
                          env={**os.environ, "MYSQL_PWD": password or config()["root"]},
                          creationflags=HIDDEN).stdout


def full():
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    folder = STORE / stamp
    folder.mkdir(parents=True)
    raw = mysql_command("mysqldump", ["--single-transaction", "--source-data=2",
        "--routines", "--triggers", "--events", "--hex-blob", "--default-character-set=utf8mb4",
        "--set-gtid-purged=OFF", "--databases", DATABASE])
    coord = COORD.search(raw)
    if not coord:
        raise RuntimeError("全量转储未包含 binlog 坐标。")
    first, offset = coord[1].decode("ascii"), int(coord[2])
    put(folder / "full.sql.fernet", archive_cipher().encrypt(raw))
    write_manifest(folder, {"snapshot":stamp, "created_at":now(), "database":DATABASE,
                            "start_file":first, "start_pos":offset, "next_file":first,
                            "logs":[], "checkpoint":None})
    return stamp


def fingerprint(cursor):
    """Hash application rows in primary-key order, including encrypted bytes and NULLs."""
    cursor.execute("SELECT TABLE_NAME name FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s "
                   "AND TABLE_TYPE='BASE TABLE' ORDER BY TABLE_NAME", (DATABASE,))
    tables = sorted(row["name"] for row in cursor.fetchall())
    result = {}
    def serialize(obj):
        return obj.hex() if isinstance(obj, bytes) else str(obj)
    for table in tables:
        cursor.execute("SELECT COLUMN_NAME n FROM information_schema.KEY_COLUMN_USAGE "
                       "WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s AND CONSTRAINT_NAME='PRIMARY' "
                       "ORDER BY ORDINAL_POSITION", (DATABASE, table))
        keys = ",".join("`" + r["n"].replace("`","``") + "`" for r in cursor.fetchall())
        quoted = table.replace("`", "``")
        cursor.execute(f"SELECT * FROM `{quoted}` ORDER BY {keys}")
        digest = hashlib.sha256()
        count = 0
        for row in cursor:
            digest.update(json.dumps(row, default=serialize, sort_keys=True,
                                     ensure_ascii=False).encode("utf-8") + b"\n")
            count += 1
        result[table] = {"rows":count, "sha256":digest.hexdigest()}
    for obj, view, schema, column in (
            ("views","VIEWS","TABLE_SCHEMA","TABLE_NAME"),
            ("triggers","TRIGGERS","TRIGGER_SCHEMA","TRIGGER_NAME"),
            ("routines","ROUTINES","ROUTINE_SCHEMA","ROUTINE_NAME"),
            ("events","EVENTS","EVENT_SCHEMA","EVENT_NAME")):
        cursor.execute(f"SELECT {column} n FROM information_schema.{view} WHERE {schema}=%s "
                       f"ORDER BY {column}", (DATABASE,))
        result["#" + obj] = [r["n"] for r in cursor.fetchall()]
    return result


def incremental(folder):
    # The MySQL named lock serializes archivists and is released even on process exit.
    cipher = archive_cipher()
    with connect(admin=True) as conn, conn.cursor() as cur:
        cur.execute("SELECT GET_LOCK('garden_archive',10) ok")
        if not cur.fetchone()["ok"]:
            raise RuntimeError("另一个增量备份正在运行，请稍后重试。")
        manifest = read_manifest(folder)
        cur.execute("FLUSH TABLES WITH READ LOCK")
        try:
            cur.execute("FLUSH BINARY LOGS")
            cur.execute("SHOW BINARY LOGS")
            names = [r["Log_name"] for r in cur.fetchall()]
            if manifest["next_file"] not in names:
                raise RuntimeError("所需日志已过期，请创建新的全量快照。")
            completed = names[names.index(manifest["next_file"]):-1]
            cur.execute("SELECT @@datadir location")
            datadir = Path(cur.fetchone()["location"])
            checkpoint = fingerprint(cur)
        finally:
            cur.execute("UNLOCK TABLES")
        for log in completed:
            if not LOG_NAME.fullmatch(log):
                raise RuntimeError("日志文件名与课程实例不匹配。")
            put(folder / (log + ".fernet"), cipher.encrypt((datadir / log).read_bytes()))
        manifest["logs"] += completed
        manifest.update(next_file=names[-1], checkpoint=checkpoint, archived_at=now())
        write_manifest(folder, manifest)
    return len(completed)


@contextmanager
def temporary_mysql():
    # TemporaryDirectory owns only the new drill directory that it created.
    with tempfile.TemporaryDirectory(prefix="garden-restore-") as temp:
        root = Path(temp)
        data = root / "data"
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        password = secrets.token_hex(32)
        init = root / "account.sql"
        init.write_text("ALTER USER 'root'@'localhost' IDENTIFIED BY '"+password+"';\n"
                        "CREATE USER IF NOT EXISTS 'root'@'127.0.0.1' IDENTIFIED BY '"+password+"';\n"
                        "GRANT ALL ON *.* TO 'root'@'127.0.0.1' WITH GRANT OPTION;\n"
                        "GRANT SYSTEM_USER, SYSTEM_VARIABLES_ADMIN, SESSION_VARIABLES_ADMIN,"
                        "BINLOG_ADMIN ON *.* TO 'root'@'127.0.0.1';\n", encoding="ascii")
        common = [executable("mysqld"), "--no-defaults", "--basedir="+str(binaries().parent),
                  "--datadir="+str(data), "--log-error="+str(root/"restore.log")]
        subprocess.run(common + ["--initialize-insecure"], check=True, creationflags=HIDDEN)
        process = subprocess.Popen(common + ["--init-file="+str(init), "--port="+str(port),
            "--bind-address=127.0.0.1", "--mysqlx=OFF", "--skip-log-bin",
            "--event-scheduler=OFF", "--innodb-buffer-pool-size=64M"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=HIDDEN)
        try:
            for _ in range(100):
                try:
                    probe = pymysql.connect(host="127.0.0.1",port=port,user="root",
                                            password=password,connect_timeout=1)
                    probe.close()
                    break
                except pymysql.OperationalError:
                    if process.poll() is not None:
                        raise RuntimeError("演练实例未启动。")
                    time.sleep(.25)
            else:
                raise RuntimeError("演练实例启动超时。")
            init.unlink(missing_ok=True)
            yield root, port, password
        finally:
            if process.poll() is None:
                subprocess.run([executable("mysqladmin"), "--no-defaults", "-h127.0.0.1", "-P"+str(port),
                                "-uroot", "shutdown"], creationflags=HIDDEN, capture_output=True,
                               env={**os.environ,"MYSQL_PWD":password}, timeout=30)
                if process.poll() is None:
                    try:
                        process.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        process.terminate()
                        process.wait(timeout=10)


def drill(folder, export=None):
    start = time.monotonic()
    manifest = read_manifest(folder)
    if manifest["checkpoint"] is None:
        raise ValueError("请先运行 incremental 生成可验证的恢复点。")
    cipher = archive_cipher()
    with temporary_mysql() as (root, port, password):
        def apply(sql):
            mysql_command("mysql", ["--binary-mode", "--default-character-set=utf8mb4"],
                          port=port, password=password, data=sql)
        apply(cipher.decrypt((folder / "full.sql.fernet").read_bytes()))
        for i, name in enumerate(manifest["logs"]):
            if not LOG_NAME.fullmatch(name):
                raise ValueError("归档日志名无效。")
            binfile = root / name
            binfile.write_bytes(cipher.decrypt((folder / (name+".fernet")).read_bytes()))
            args = [executable("mysqlbinlog"), "--no-defaults", "--database="+DATABASE,
                    "--skip-gtids", "--start-position="+str(manifest["start_pos"] if i==0 else 4),
                    str(binfile)]
            apply(subprocess.check_output(args, creationflags=HIDDEN))
        with pymysql.connect(host="127.0.0.1",port=port,user="root",password=password,
                             database=DATABASE,cursorclass=pymysql.cursors.DictCursor) as con, con.cursor() as cur:
            actual = fingerprint(cur)
        if actual != manifest["checkpoint"]:
            mismatch = [k for k in set(actual)|set(manifest["checkpoint"]) if actual.get(k)!=manifest["checkpoint"].get(k)]
            raise RuntimeError("恢复校验失败："+", ".join(sorted(mismatch)))
        if export is not None:
            recovered = mysql_command("mysqldump", ["--single-transaction","--routines","--triggers",
                "--events","--hex-blob","--default-character-set=utf8mb4","--set-gtid-purged=OFF",
                "--databases",DATABASE], port=port,password=password)
            with export.open("xb") as target:
                target.write(recovered)
    return {"snapshot":folder.name, "verified_at":now(), "archived_at":manifest["archived_at"],
            "tables":sum(not k.startswith("#") for k in actual), "binlogs":len(manifest["logs"]),
            "rows":sum(v["rows"] for k,v in actual.items() if not k.startswith("#")),
            "restore_seconds":round(time.monotonic()-start,2), "result":"PASS"}


def main():
    p = argparse.ArgumentParser(description="青荫本地加密备份与隔离恢复演练")
    p.add_argument("command", choices=("full","incremental","drill"))
    p.add_argument("--snapshot",help="默认选择最近一次全量快照")
    p.add_argument("--export",type=Path,help="将已校验恢复点导出为新的 SQL 文件，仅用于 drill")
    a = p.parse_args()
    if a.export is not None and a.command != "drill":
        p.error("--export 仅适用于 drill")
    if a.command == "full":
        print(full())
    elif a.command == "incremental":
        folder = snapshot_dir(a.snapshot)
        print(f"{folder.name}: archived {incremental(folder)} binlog(s)")
    else:
        print(json.dumps(drill(snapshot_dir(a.snapshot),a.export),ensure_ascii=False,indent=2))


if __name__ == "__main__":
    main()
