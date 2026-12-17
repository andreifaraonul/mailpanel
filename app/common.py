"""MailPanel - shared helpers: config, database, passwords, CSRF, rate limiting."""
import crypt
import hmac
import json
import os
import re
import secrets
import sqlite3
import subprocess
import sys
import time

from flask import g, session, request, abort
from markupsafe import Markup

CONFIG_PATH = os.environ.get('MAILPANEL_CONFIG', '/etc/mailpanel/config.json')
HELPER = '/opt/mailpanel/bin/mp-helper'


def _load_config():
    with open(CONFIG_PATH) as f:
        return json.load(f)


CONFIG = _load_config()
DB_PATH = CONFIG.get('db', '/var/lib/mailpanel/mail.db')
_cfg_cache = {'mtime': None, 'data': CONFIG}


def cfg():
    """Config that follows changes on disk (hostname/IP can be changed from the panel)."""
    try:
        m = os.stat(CONFIG_PATH).st_mtime
        if m != _cfg_cache['mtime']:
            _cfg_cache['data'] = _load_config()
            _cfg_cache['mtime'] = m
    except (OSError, ValueError):
        pass
    return _cfg_cache['data']


SCHEMA = """
CREATE TABLE IF NOT EXISTS domains (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1,
    dns_status TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS mailboxes (
    id INTEGER PRIMARY KEY,
    domain_id INTEGER NOT NULL REFERENCES domains(id) ON DELETE CASCADE,
    local_part TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    quota_mb INTEGER NOT NULL DEFAULT 2048,
    signature TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    ar_enabled INTEGER NOT NULL DEFAULT 0,
    ar_name TEXT NOT NULL DEFAULT '',
    ar_subject TEXT NOT NULL DEFAULT '',
    ar_body TEXT NOT NULL DEFAULT '',
    ar_start TEXT NOT NULL DEFAULT '',
    ar_end TEXT NOT NULL DEFAULT '',
    ar_days INTEGER NOT NULL DEFAULT 1,
    fwd_to TEXT NOT NULL DEFAULT '',
    fwd_keep INTEGER NOT NULL DEFAULT 1,
    remote_avatars INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS aliases (
    id INTEGER PRIMARY KEY,
    domain_id INTEGER NOT NULL REFERENCES domains(id) ON DELETE CASCADE,
    source TEXT NOT NULL UNIQUE,
    destination TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS avatars (
    email TEXT PRIMARY KEY,
    mime TEXT NOT NULL,
    data BLOB NOT NULL,
    updated INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS admins (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    password TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS login_attempts (
    ip TEXT NOT NULL,
    kind TEXT NOT NULL,
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mailboxes_domain ON mailboxes(domain_id);
CREATE INDEX IF NOT EXISTS idx_aliases_domain ON aliases(domain_id);
CREATE INDEX IF NOT EXISTS idx_attempts ON login_attempts(ip, kind, ts);
"""

MAILBOX_STATUS = {
    'active': ('Activă', 'ok', 'Se poate autentifica și primește mail.'),
    'suspended': ('Suspendată', 'warn', 'Nu se poate autentifica (webmail/IMAP/SMTP), dar continuă să primească mail.'),
    'blocked': ('Blocată', 'bad', 'Nu se poate autentifica și mailurile către ea sunt respinse.'),
}


AUTOREPLY_COLUMNS = [
    ('ar_enabled', "INTEGER NOT NULL DEFAULT 0"), ('ar_subject', "TEXT NOT NULL DEFAULT ''"),
    ('ar_body', "TEXT NOT NULL DEFAULT ''"), ('ar_start', "TEXT NOT NULL DEFAULT ''"),
    ('ar_end', "TEXT NOT NULL DEFAULT ''"), ('ar_days', "INTEGER NOT NULL DEFAULT 1"),
    ('fwd_to', "TEXT NOT NULL DEFAULT ''"), ('fwd_keep', "INTEGER NOT NULL DEFAULT 1"),
    ('remote_avatars', "INTEGER NOT NULL DEFAULT 1"), ('ar_name', "TEXT NOT NULL DEFAULT ''"),
]


def migrate(con):
    """Create tables and upgrade older databases in place."""
    con.executescript(SCHEMA)
    cols = {r[1] for r in con.execute('PRAGMA table_info(mailboxes)')}
    if 'status' not in cols:
        con.execute("ALTER TABLE mailboxes ADD COLUMN status TEXT NOT NULL DEFAULT 'active'")
        if 'active' in cols:
            con.execute("UPDATE mailboxes SET status='blocked' WHERE active=0")
    if 'active' in cols:
        con.execute('ALTER TABLE mailboxes DROP COLUMN active')
    for col, ddl in AUTOREPLY_COLUMNS:
        if col not in cols:
            con.execute('ALTER TABLE mailboxes ADD COLUMN %s %s' % (col, ddl))
    dcols = {r[1] for r in con.execute('PRAGMA table_info(domains)')}
    if 'dns_status' not in dcols:
        con.execute("ALTER TABLE domains ADD COLUMN dns_status TEXT NOT NULL DEFAULT ''")
    acols = {r[1] for r in con.execute('PRAGMA table_info(aliases)')}
    if 'name' not in acols:
        con.execute("ALTER TABLE aliases ADD COLUMN name TEXT NOT NULL DEFAULT ''")
    con.commit()


_LABEL = r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
DOMAIN_RE = re.compile(r'^(?=.{3,253}$)(?:' + _LABEL + r'\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?$')
LOCAL_RE = re.compile(r'^[a-z0-9](?:[a-z0-9._+-]{0,62}[a-z0-9])?$')
EMAIL_RE = re.compile(r'^[^@\s,;<>"]{1,64}@[^@\s,;<>"]{3,253}$')


def valid_local(s):
    return bool(LOCAL_RE.match(s)) and '..' not in s


def normalize_domain(name):
    name = (name or '').strip().lower().rstrip('.')
    try:
        name = name.encode('idna').decode('ascii')
    except UnicodeError:
        return None
    return name if DOMAIN_RE.match(name) else None


# ---------- database ----------
def connect_db():
    con = sqlite3.connect(DB_PATH, timeout=15)
    con.row_factory = sqlite3.Row
    con.execute('PRAGMA foreign_keys=ON')
    return con


def get_db():
    if 'db' not in g:
        g.db = connect_db()
    return g.db


def close_db(_exc=None):
    con = g.pop('db', None)
    if con is not None:
        con.close()


def get_setting(key, default=''):
    row = get_db().execute('SELECT value FROM settings WHERE key=?', (key,)).fetchone()
    return row['value'] if row else default


def set_setting(key, value):
    db = get_db()
    db.execute('INSERT INTO settings (key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
               (key, value))
    db.commit()


# ---------- passwords (SHA512-CRYPT, understood natively by Dovecot) ----------
def hash_password(pw):
    return '{SHA512-CRYPT}' + crypt.crypt(pw, crypt.mksalt(crypt.METHOD_SHA512))


def verify_password(pw, stored):
    if not stored:
        crypt.crypt(pw or 'x', crypt.mksalt(crypt.METHOD_SHA512))  # similar timing
        return False
    h = stored.split('}', 1)[1] if stored.startswith('{') else stored
    out = crypt.crypt(pw, h)
    return bool(out) and hmac.compare_digest(out, h)


def password_problem(pw):
    if len(pw) < 8:
        return 'Parola trebuie să aibă minim 8 caractere.'
    if len(pw) > 200:
        return 'Parola este prea lungă.'
    if any(ord(c) < 32 for c in pw):
        return 'Parola conține caractere invalide.'
    return None


# ---------- CSRF ----------
def csrf_token():
    if '_csrf' not in session:
        session['_csrf'] = secrets.token_urlsafe(32)
    return session['_csrf']


def new_csrf():
    session['_csrf'] = secrets.token_urlsafe(32)


def csrf_field():
    return Markup('<input type="hidden" name="_csrf" value="%s">' % csrf_token())


def check_csrf():
    if request.method == 'POST' and request.path.lower() != '/autodiscover/autodiscover.xml':
        tok = session.get('_csrf')
        sent = request.form.get('_csrf') or request.headers.get('X-CSRF-Token')
        if not tok or not sent or not hmac.compare_digest(tok, sent):
            abort(400, 'Token CSRF invalid. Reîncarcă pagina și încearcă din nou.')


# ---------- brute force protection ----------
def client_ip():
    return request.remote_addr or '?'


def rate_limited(kind, limit=10, window=900):
    db = get_db()
    db.execute('DELETE FROM login_attempts WHERE ts < ?', (time.time() - window,))
    db.commit()
    n = db.execute('SELECT COUNT(*) FROM login_attempts WHERE ip=? AND kind=?',
                   (client_ip(), kind)).fetchone()[0]
    return n >= limit


def record_fail(kind):
    print('MAILPANEL-AUTH-FAIL kind=%s ip=%s' % (kind, client_ip()), file=sys.stderr, flush=True)
    db = get_db()
    db.execute('INSERT INTO login_attempts (ip, kind, ts) VALUES (?,?,?)', (client_ip(), kind, time.time()))
    db.commit()


# ---------- privileged helper (runs as root through sudo, strict argument checks) ----------
def run_helper(*args, timeout=120):
    try:
        p = subprocess.run(['sudo', '-n', HELPER] + list(args), capture_output=True,
                           text=True, timeout=timeout)
        return p.returncode == 0, (p.stdout or '') + (p.stderr or '')
    except Exception as e:  # noqa
        return False, str(e)


def fmt_size(n):
    n = float(n or 0)
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or unit == 'GB':
            return ('%d %s' % (n, unit)) if unit == 'B' else ('%.1f %s' % (n, unit))
        n /= 1024


def fmt_quota(mb):
    mb = int(mb or 0)
    if mb <= 0:
        return 'nelimitat'
    for unit, k in (('TB', 1048576), ('GB', 1024)):
        if mb >= k and mb % (k // 4 or 1) == 0:
            v = mb / k
            return ('%g %s' % (round(v, 2), unit)).replace('.', ',')
    return '%d MB' % mb


def quota_parts(mb):
    mb = int(mb or 0)
    if mb <= 0:
        return '', 'unlimited'
    for unit, k in (('TB', 1048576), ('GB', 1024)):
        if mb >= k and mb % k == 0:
            return mb // k, unit
    return mb, 'MB'


def quota_from_text(v):
    """'10G', '500M', '2T', '2048' (MB), 'nelimitat' / 'unlimited' / '0' -> MB (0 = unlimited); None if invalid."""
    v = (v or '').strip().lower().replace(',', '.')
    if v in ('0', 'nelimitat', 'unlimited', 'inf', 'none', '-'):
        return 0
    m = re.match(r'^(\d+(?:\.\d+)?)\s*(m|mb|g|gb|t|tb)?$', v)
    if not m:
        return None
    mb = int(round(float(m.group(1)) * {'m': 1, 'mb': 1, 'g': 1024, 'gb': 1024, 't': 1048576, 'tb': 1048576}[m.group(2) or 'm']))
    return min(mb, 100 * 1024 * 1024) if mb > 0 else 0
