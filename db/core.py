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
BASE_RUNTIME = Path(os.getenv('GARDEN_RUNTIME', Path(os.getenv('LOCALAPPDATA', Path.home())) / 'UrbanGarden' / INSTANCE))
SIMPLE_DATA = os.getenv('GARDEN_SIMPLE_DATA') == '1'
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
