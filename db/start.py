"""Create or start a project-specific MySQL 8 instance using existing binaries only."""
import json
import os
import secrets
import shutil
import socket
import subprocess
import time
import sys
from pathlib import Path

import pymysql
from db.core import ROOT, RUNTIME, CONFIG, DATABASE, connect, config

HIDDEN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def binaries():
    candidates = [Path(os.getenv('GARDEN_MYSQL_HOME', '.')) / 'bin',
                  Path('D:/mysql/mysql-8.0.36-winx64/bin'),
                  Path('C:/Program Files/MySQL/MySQL Server 8.0/bin')]
    name = 'mysqld.exe' if os.name == 'nt' else 'mysqld'
    if shutil.which(name):
        candidates.append(Path(shutil.which(name)).parent)
    for path in candidates:
        if (path / name).is_file():
            return path.resolve()
    raise RuntimeError('未找到 MySQL 8.0.22+。请设置 GARDEN_MYSQL_HOME 为安装根目录。')


def executable(name):
    return str(binaries() / (name + ('.exe' if os.name == 'nt' else '')))


def invoke_sql(source, *, schema=DATABASE, port=None):
    args = [executable('mysql'), '--no-defaults', '-h127.0.0.1',
            '-P' + str(port or config()['port']), '-uroot', '--default-character-set=utf8mb4']
    if schema:
        args.append(schema)
    subprocess.run(args, input=source, env={**os.environ, 'MYSQL_PWD':config()['root']},
                   check=True, creationflags=HIDDEN)

def migrate_v4():
    # MySQL 8 lacks ADD COLUMN IF NOT EXISTS. One atomic ALTER per table
    # makes an interrupted upgrade safe to retry.
    invoke_sql((ROOT/'db'/'schema.sql').read_bytes())
    changes = {
        ('treatments', 'plan_id'): """ALTER TABLE treatments ADD plan_id INT NULL UNIQUE,
                                     ADD FOREIGN KEY(plan_id) REFERENCES treatment_plans(id)""",
        ('irrigation_advice', 'confirmed_at'): """ALTER TABLE irrigation_advice ADD confirmed_at DATETIME NULL,
                         MODIFY status ENUM('待确认','已确认','不执行','已执行') NOT NULL DEFAULT '待确认'""",
        ('irrigation', 'advice_id'): """ALTER TABLE irrigation ADD advice_id INT NULL UNIQUE,
                                      ADD FOREIGN KEY(advice_id) REFERENCES irrigation_advice(id)""",
        ('notices', 'resolved_at'): "ALTER TABLE notices ADD resolved_at DATETIME NULL",
    }
    with connect(admin=True) as conn, conn.cursor() as cur:
        for (table, column), statement in changes.items():
            cur.execute("""SELECT 1 FROM information_schema.COLUMNS
                           WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s AND COLUMN_NAME=%s""", (table,column))
            if not cur.fetchone():
                cur.execute(statement)
    for name in ('views.sql','routines.sql'):
        invoke_sql((ROOT/'db'/name).read_bytes())


def start():
    RUNTIME.mkdir(parents=True, exist_ok=True)
    if not CONFIG.exists():
        cfg = {'port':int(os.getenv('GARDEN_DB_PORT','33327')), 'root':secrets.token_hex(32),
               'app':secrets.token_hex(32)}
        with CONFIG.open('x',encoding='utf-8') as out:
            json.dump(cfg,out)
        if os.name != 'nt':
            CONFIG.chmod(0o600)
    cfg = config()
    data = RUNTIME/'data'
    running = False
    try:
        with connect(admin=True,schema=None) as conn, conn.cursor() as cur:
            cur.execute('SELECT @@datadir p')
            if Path(cur.fetchone()['p']).resolve() != data.resolve():
                raise RuntimeError('端口上的实例目录与本项目不符。')
            running = True
    except pymysql.err.OperationalError as error:
        if error.args[0] != 2003:
            raise RuntimeError('项目端口已被其他实例占用或凭据不匹配') from error
    if not running:
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',cfg['port']))
        options = [executable('mysqld'), '--no-defaults', '--basedir='+str(binaries().parent),
                   '--datadir='+str(data), '--log-error='+str(RUNTIME/'mysql.log')]
        if not (data/'mysql').is_dir():
            subprocess.run(options+['--initialize-insecure'],check=True,creationflags=HIDDEN)
        init = RUNTIME/'initialize-account.sql'
        # The password is random hexadecimal and the file is confined to the user profile.
        init.write_text(
            "ALTER USER 'root'@'localhost' IDENTIFIED BY '"+cfg['root']+"';\n"
            "CREATE USER IF NOT EXISTS 'root'@'127.0.0.1' IDENTIFIED BY '"+cfg['root']+"';\n"
            "GRANT ALL ON *.* TO 'root'@'127.0.0.1' WITH GRANT OPTION;\n"
            "GRANT SYSTEM_USER, SYSTEM_VARIABLES_ADMIN, SESSION_VARIABLES_ADMIN, BINLOG_ADMIN, BACKUP_ADMIN ON *.* TO 'root'@'127.0.0.1';\n",
            encoding='ascii')
        flags = HIDDEN | getattr(subprocess,'CREATE_NEW_PROCESS_GROUP',0)
        subprocess.Popen(options+['--init-file='+str(init),'--port='+str(cfg['port']),
                         '--bind-address=127.0.0.1','--mysqlx=OFF','--server-id=33327',
                         '--log-bin=garden-bin','--binlog-format=ROW','--binlog-expire-logs-seconds=1209600',
                         '--event-scheduler=ON','--innodb-buffer-pool-size=128M','--skip-name-resolve'],
                         creationflags=flags,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL,start_new_session=(os.name!='nt'))
        for _ in range(100):
            try:
                with connect(admin=True,schema=None):
                    break
            except pymysql.err.OperationalError:
                time.sleep(.35)
        else:
            raise RuntimeError(f'MySQL 启动未完成，请检查 {RUNTIME / "mysql.log"}')
        init.unlink(missing_ok=True)
    with connect(admin=True,schema=None) as conn, conn.cursor() as cur:
        cur.execute('CREATE DATABASE IF NOT EXISTS urban_garden CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci')
        cur.execute("CREATE USER IF NOT EXISTS 'garden_app'@'127.0.0.1' IDENTIFIED BY %s",(cfg['app'],))
        cur.execute("GRANT SELECT,INSERT,UPDATE,DELETE,EXECUTE ON urban_garden.* TO 'garden_app'@'127.0.0.1'")
    if '--engine-only' in sys.argv:
        return
    fresh = not (RUNTIME/'schema-ready-v2').exists()
    if fresh:
        for name in ('schema.sql','views.sql','routines.sql'):
            invoke_sql((ROOT/'db'/name).read_bytes())
        from db.seed import seed
        seed()
        (RUNTIME/'schema-ready-v2').touch()
    elif not (RUNTIME/'schema-ready-v4').exists():
        migrate_v4()
        invoke_sql(b"CALL refresh_notices();")
    (RUNTIME/'schema-ready-v3').touch(exist_ok=True)
    (RUNTIME/'schema-ready-v4').touch(exist_ok=True)
    if not (RUNTIME/'schema-ready-v5').exists():
        if not fresh:
            invoke_sql((ROOT/'db'/'schema.sql').read_bytes())
        invoke_sql((ROOT/'db'/'ingestion_backfill.sql').read_bytes())
        (RUNTIME/'schema-ready-v5').touch()
    print(f'MySQL {DATABASE} ready at 127.0.0.1:{cfg["port"]}')


if __name__ == '__main__':
    start()
