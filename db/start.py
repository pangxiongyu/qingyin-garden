"""Create or start a project-specific MySQL 8 instance using existing binaries only."""
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import time
import sys
from pathlib import Path

import pymysql
from db.core import ROOT, RUNTIME, CONFIG, DATABASE, SIMPLE_DATA, connect, config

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

def routine_sections():
    source = (ROOT/'db'/'routines.sql').read_bytes()
    core, separator, guards = source.partition(b'-- BEGIN IRRIGATION V6 GUARDS')
    if not separator or not core.strip() or not guards.strip():
        raise RuntimeError('routines.sql 缺少灌溉 v6 守卫分区。')
    return core, guards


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
    invoke_sql((ROOT/'db'/'views.sql').read_bytes())
    invoke_sql(routine_sections()[0])


IRRIGATION_CHECKS = (
    ('inspections', 'ck_inspection_repair_reason',
     "((handling <> '转维修') OR ((problem IS NOT NULL) AND (NOT(REGEXP_LIKE(problem,'^[[:space:]]*$')))))"),
    ('irrigation_advice', 'ck_irrigation_confirmation',
     "((status NOT IN ('已确认','已执行')) OR ((reviewer_id IS NOT NULL) AND (confirmed_at IS NOT NULL)))"),
)
IRRIGATION_OBJECTS = (
    ('PROCEDURE', 'check_irrigation_window', 'Create Procedure'),
    ('TRIGGER', 'irrigation_window_update', 'SQL Original Statement'),
    ('TRIGGER', 'irrigation_window_insert_v6', 'SQL Original Statement'),
)
APPLICATION_ACCOUNT = "'garden_app'@'127.0.0.1'"
LEGACY_IRRIGATION_GUARD = 'irrigation_advice_guard'


def sql_definition(sql):
    # Normalize server formatting while preserving string values and expression grouping.
    tokens = re.findall(r"'(?:''|[^'])*'|`[^`]+`|--[^\n]*|[\w]+|<>|>=|<=|<=>|[^\s]", sql)
    return tuple(token if token.startswith("'") else token.strip('`').lower()
                 for token in tokens if not token.startswith(('--', '_utf8mb4')))


def irrigation_check_state(cur, table, name, expression):
    cur.execute(
        "SELECT t.ENFORCED AS enforced, c.CHECK_CLAUSE AS clause "
        "FROM information_schema.TABLE_CONSTRAINTS t "
        "JOIN information_schema.CHECK_CONSTRAINTS c "
        "ON c.CONSTRAINT_SCHEMA=t.CONSTRAINT_SCHEMA AND c.CONSTRAINT_NAME=t.CONSTRAINT_NAME "
        "WHERE t.TABLE_SCHEMA=DATABASE() AND t.TABLE_NAME=%s "
        "AND t.CONSTRAINT_NAME=%s AND t.CONSTRAINT_TYPE='CHECK'",
        (table, name))
    row = cur.fetchone()
    if not row:
        return False
    clause = row['clause']
    # MySQL 8.0.46 CHECK_CLAUSE can return escaped UTF-8 bytes as Latin-1 characters.
    escaped_quote = chr(92) + "'"
    if escaped_quote in clause:
        clause = clause.encode('latin-1').decode('utf-8').replace(escaped_quote, "'")
    if row['enforced'] != 'YES' or sql_definition(clause) != sql_definition(expression):
        raise RuntimeError(f'{name} 定义或启用状态不符合 v6：{clause}')
    return True


def irrigation_object_state(cur, spec, ddl, definer):
    kind, name, definition_column = spec
    try:
        cur.execute(f'SHOW CREATE {kind} `{name}`')
    except pymysql.err.OperationalError as error:
        if error.args[0] != {'PROCEDURE': 1305, 'TRIGGER': 1360}[kind]:
            raise
        return False
    actual = cur.fetchone()[definition_column]
    user, host = definer.rsplit('@', 1)
    header = re.match(r'CREATE\s+DEFINER\s*=\s*`([^`]+)`@`([^`]+)`\s+', actual, re.I)
    if not header or header.groups() != (user, host) or sql_definition(
            'CREATE ' + actual[header.end():]) != sql_definition(ddl):
        raise RuntimeError(f'{kind} {name} 的真实定义或执行账号与 v6 不一致。')
    return True


def irrigation_statements():
    # Keep guards out of the bulk load so v6 can install and verify each object.
    script = routine_sections()[1].decode('utf-8').replace('\r\n', '\n').strip()
    prefix, suffix = 'DELIMITER //\n', 'DELIMITER ;'
    if not script.startswith(prefix) or not script.endswith(suffix):
        raise RuntimeError('灌溉 v6 SQL 缺少脚本分隔符。')
    parts = script[len(prefix):-len(suffix)].strip().split('//')
    by_name = {}
    for part in parts:
        if not part.strip():
            continue
        ddl = part.strip()
        found = re.match(r'CREATE (PROCEDURE|TRIGGER) (\w+)', ddl)
        if not found or found.groups() in by_name:
            raise RuntimeError('灌溉 v6 SQL 含有非预期语句。')
        by_name[found.groups()] = ddl
    if set(by_name) != {(kind, name) for kind, name, _ in IRRIGATION_OBJECTS}:
        raise RuntimeError('灌溉 v6 SQL 缺少必要的保护对象。')
    return [by_name[spec[:2]] for spec in IRRIGATION_OBJECTS]


def migrate_irrigation(*, upgrading=False):
    ready = RUNTIME/'schema-ready-v6'
    pending = RUNTIME/'schema-installing-v6'
    ddls = irrigation_statements()
    with connect(admin=True) as conn, conn.cursor() as cur:
        cur.execute("SELECT GET_LOCK(CONCAT(DATABASE(), ':irrigation-v6'), 10) AS acquired")
        if cur.fetchone()['acquired'] != 1:
            raise RuntimeError('无法取得灌溉 v6 升级锁。')
        cur.execute('SELECT CURRENT_USER() AS account')
        definer = cur.fetchone()['account']

        def checks():
            return [irrigation_check_state(cur, *spec) for spec in IRRIGATION_CHECKS]

        def objects():
            return [irrigation_object_state(cur, spec, ddl, definer)
                    for spec, ddl in zip(IRRIGATION_OBJECTS, ddls)]

        def before_insert_order():
            cur.execute(
                "SELECT TRIGGER_NAME AS name, ACTION_ORDER AS position "
                "FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA=DATABASE() "
                "AND EVENT_OBJECT_TABLE='irrigation' AND ACTION_TIMING='BEFORE' "
                "AND EVENT_MANIPULATION='INSERT'")
            return {row['name']: row['position'] for row in cur.fetchall()}

        if upgrading and ready.exists() and not pending.exists():
            try:
                if all(checks()) and all(objects()) and LEGACY_IRRIGATION_GUARD not in before_insert_order():
                    return
            except RuntimeError:
                # Enter maintenance before reporting incompatible objects.
                pass

        if upgrading:
            ready.unlink(missing_ok=True)
            if not pending.exists():
                cur.execute("SELECT account_locked AS locked FROM mysql.user "
                            "WHERE User='garden_app' AND Host='127.0.0.1'")
                if cur.fetchone()['locked'] != 'N':
                    raise RuntimeError('应用账号已经锁定，请核对外部维护状态。')
                pending.touch()
            cur.execute(f'ALTER USER {APPLICATION_ACCOUNT} ACCOUNT LOCK')
            cur.execute("SELECT COUNT(*) AS active FROM information_schema.PROCESSLIST WHERE USER='garden_app'")
            if cur.fetchone()['active']:
                raise RuntimeError('请停止旧应用并等待连接退出，再重启完成灌溉升级。')

        for table, _, expression in IRRIGATION_CHECKS:
            cur.execute(f'SELECT id FROM {table} WHERE NOT ({expression}) LIMIT 1')
            if cur.fetchone():
                raise RuntimeError(f'{table} 存在不符合灌溉新规则的历史数据，请先人工核对。')

        # Check existing objects before changing the schema. A name collision is not a valid installation.
        installed_checks = checks()
        installed_objects = objects()
        for (table, name, expression), exists in zip(IRRIGATION_CHECKS, installed_checks):
            if not exists:
                cur.execute(f'ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({expression})')
        for ddl, exists in zip(ddls, installed_objects):
            if not exists:
                cur.execute(ddl)

        if not all(checks()) or not all(objects()):
            raise RuntimeError('灌溉 v6 保护对象尚未全部安装。')
        insert_order = before_insert_order()
        if LEGACY_IRRIGATION_GUARD in insert_order:
            if insert_order['irrigation_window_insert_v6'] <= insert_order[LEGACY_IRRIGATION_GUARD]:
                raise RuntimeError('新版灌溉 INSERT 守卫必须在旧守卫之后执行。')
            cur.execute(f'DROP TRIGGER `{LEGACY_IRRIGATION_GUARD}`')
        if not all(checks()) or not all(objects()) or LEGACY_IRRIGATION_GUARD in before_insert_order():
            raise RuntimeError('灌溉 v6 切换后校验失败。')
        if upgrading:
            ready.touch()
            cur.execute(f'ALTER USER {APPLICATION_ACCOUNT} ACCOUNT UNLOCK')
            pending.unlink()


def start():
    RUNTIME.mkdir(parents=True, exist_ok=True)
    if not CONFIG.exists():
        port = os.getenv('GARDEN_SIMPLE_DB_PORT','33328') if SIMPLE_DATA else os.getenv('GARDEN_DB_PORT','33327')
        cfg = {'port':int(port), 'root':secrets.token_hex(32),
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
            if Path(cur.fetchone()['p']).resolve() == data.resolve():
                running = True
    except pymysql.err.OperationalError as error:
        if error.args[0] not in (2003, 1045):
            raise RuntimeError('项目端口已被其他实例占用或凭据不匹配') from error
    if not running:
        for candidate_port in (cfg['port'], *range(33329, 33400)):
            with socket.socket() as sock:
                try:
                    sock.bind(('127.0.0.1', candidate_port))
                    if candidate_port != cfg['port']:
                        cfg['port'] = candidate_port
                        CONFIG.write_text(json.dumps(cfg), encoding='utf-8')
                    break
                except OSError:
                    continue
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
        for name in ('schema.sql','views.sql'):
            invoke_sql((ROOT/'db'/name).read_bytes())
        invoke_sql(routine_sections()[0])
        migrate_irrigation()
        if SIMPLE_DATA:
            from db.simple_seed import seed
        else:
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
    if fresh:
        (RUNTIME/'schema-ready-v6').touch()
    else:
        migrate_irrigation(upgrading=True)
    from db.demo_samples import sync_agreement_ids
    with connect(admin=True) as conn, conn.cursor() as cur:
        sync_agreement_ids(cur)
        conn.commit()
    print(f'MySQL {DATABASE} ready at 127.0.0.1:{cfg["port"]}')


if __name__ == '__main__':
    start()
