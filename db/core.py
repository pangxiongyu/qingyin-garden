"""Connection, transaction and privacy primitives shared by the web/API and seed."""
import base64
import hashlib
import hmac
import json
import os
from contextlib import contextmanager
from pathlib import Path

import bcrypt
import pymysql
from pymysql.cursors import DictCursor

ROOT = Path(__file__).resolve().parents[1]
INSTANCE = hashlib.sha256(str(ROOT).lower().encode()).hexdigest()[:12]
SIMPLE_DATA = os.getenv('GARDEN_SIMPLE_DATA') == '1'


def _resolve_base_runtime():
    if 'GARDEN_RUNTIME' in os.environ:
        return Path(os.environ['GARDEN_RUNTIME'])
    urban_root = Path(os.getenv('LOCALAPPDATA', Path.home())) / 'UrbanGarden'
    default_base = urban_root / INSTANCE
    if not urban_root.is_dir():
        return default_base

    for entry in list(urban_root.iterdir()):
        if not entry.is_dir():
            continue
        priv = entry / 'private.json'
        if priv.is_file() and not (entry / 'data' / 'mysql').is_dir():
            try:
                priv.unlink()
            except OSError:
                pass

    candidates = []
    seen = set()

    def add_candidate(base_path):
        name = base_path.name[:-7] if base_path.name.endswith('-simple') else base_path.name
        norm = urban_root / name
        if norm not in seen:
            seen.add(norm)
            candidates.append(norm)

    add_candidate(default_base)
    for ancestor in (ROOT.parent, ROOT.parent.parent):
        anc_hash = hashlib.sha256(str(ancestor).lower().encode()).hexdigest()[:12]
        add_candidate(urban_root / anc_hash)

    existing_dirs = sorted(
        (d for d in urban_root.iterdir() if d.is_dir()),
        key=lambda d: d.stat().st_mtime,
        reverse=True,
    )
    for d in existing_dirs:
        add_candidate(d)

    def target_dir(base_path):
        return base_path.with_name(base_path.name + '-simple') if SIMPLE_DATA else base_path

    for base_path in candidates:
        t = target_dir(base_path)
        priv = t / 'private.json'
        if not priv.is_file():
            continue
        try:
            cfg = json.loads(priv.read_text('utf-8'))
            with pymysql.connect(
                host='127.0.0.1',
                port=cfg['port'],
                user='root',
                password=cfg['root'],
                connect_timeout=1,
                cursorclass=DictCursor,
            ) as conn, conn.cursor() as cur:
                cur.execute('SELECT @@datadir p')
                if Path(cur.fetchone()['p']).resolve() == (t / 'data').resolve():
                    return base_path
        except Exception:
            pass

    for base_path in candidates:
        t = target_dir(base_path)
        if (t / 'data' / 'mysql').is_dir() and (t / 'private.json').is_file():
            return base_path

    for base_path in candidates:
        if (base_path / 'data' / 'mysql').is_dir() or (
            base_path.with_name(base_path.name + '-simple') / 'data' / 'mysql'
        ).is_dir():
            return base_path

    return default_base


BASE_RUNTIME = _resolve_base_runtime()
RUNTIME = BASE_RUNTIME.with_name(BASE_RUNTIME.name + '-simple') if SIMPLE_DATA else BASE_RUNTIME
CONFIG = RUNTIME / 'private.json'
DATABASE = 'urban_garden'


def config(runtime=None):
    path = CONFIG if runtime is None else runtime / 'private.json'
    if not path.is_file():
        raise RuntimeError('请先运行 python -m db.start 初始化独立数据库')
    return json.loads(path.read_text('utf-8'))


def connect(*, admin=False, schema=DATABASE, port=None, runtime=None):
    cfg = config(runtime)
    return pymysql.connect(host='127.0.0.1', port=port or cfg['port'],
                           user='root' if admin else 'garden_app',
                           password=cfg['root'] if admin else cfg['app'],
                           database=schema, charset='utf8mb4', cursorclass=DictCursor,
                           autocommit=False, connect_timeout=5, read_timeout=45,
                           init_command='SET SESSION TRANSACTION ISOLATION LEVEL READ COMMITTED')


@contextmanager
def transaction(**opts):
    conn = connect(**opts)
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


PASSWORD_SCHEME = 'bcrypt-sha256$'


def bcrypt_input(password):
    # Fixed-length encoding preserves the full UTF-8 password beyond bcrypt's 72-byte limit.
    return base64.b64encode(hashlib.sha256(password.encode('utf-8')).digest())


def hash_password(password):
    return PASSWORD_SCHEME + bcrypt.hashpw(bcrypt_input(password), bcrypt.gensalt()).decode('ascii')


def verify_password(password, encoded):
    try:
        if encoded.startswith(PASSWORD_SCHEME):
            return bcrypt.checkpw(bcrypt_input(password), encoded[len(PASSWORD_SCHEME):].encode('ascii'))
        algorithm, salt, expected = encoded.split('$')
        if algorithm != 'scrypt':
            return False
        actual = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=16384, r=8, p=1, dklen=32)
        return hmac.compare_digest(actual, base64.b64decode(expected))
    except (AttributeError, ValueError, TypeError):
        return False
