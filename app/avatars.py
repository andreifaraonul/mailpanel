"""MailPanel - profile pictures.

Own pictures: uploaded by the user (webmail) or the admin, stored in the main database
(square JPEG/PNG/WebP, resized in the browser before upload).

Pictures of other senders (only shown for verified senders, see msginfo.trusted):
  1. a mailbox of this server that has a picture
  2. BIMI logo published by the sender's domain (what Gmail / Yahoo show for brands)
  3. Gravatar of the address (used by many mail apps and sites)
  4. the website icon of the sender's company (not for free mail providers)
Remote results are cached in a separate SQLite file; failures are cached too.
"""
import base64
import hashlib
import ipaddress
import os
import re
import socket
import sqlite3
import struct
import threading
import time
import urllib.error
import urllib.request

try:
    import dns.resolver
except Exception:  # pragma: no cover
    dns = None

from common import CONFIG

MAX_OWN = 300 * 1024
MAX_REMOTE = 200 * 1024
TTL_HIT = 7 * 86400
TTL_MISS = 86400
CACHE_DB = os.path.join(os.path.dirname(CONFIG.get('db', '/var/lib/mailpanel/mail.db')), 'avatar-cache.db')
UA = 'MailPanel-Avatar/1.0'
FREEMAIL = {
    'gmail.com', 'googlemail.com', 'yahoo.com', 'yahoo.ro', 'yahoo.co.uk', 'ymail.com', 'rocketmail.com',
    'outlook.com', 'hotmail.com', 'hotmail.ro', 'live.com', 'msn.com', 'icloud.com', 'me.com', 'mac.com',
    'aol.com', 'proton.me', 'protonmail.com', 'pm.me', 'gmx.com', 'gmx.net', 'gmx.de', 'web.de', 'yandex.com',
    'yandex.ru', 'mail.ru', 'zoho.com', 'tutanota.com', 'tuta.io', 'fastmail.com', 'mail.com', 'qq.com', '163.com',
}
_sem = threading.BoundedSemaphore(4)


# ---------- image sniffing ----------
def sniff(data):
    if data[:3] == b'\xff\xd8\xff':
        return 'image/jpeg'
    if data[:8] == b'\x89PNG\r\n\x1a\n':
        return 'image/png'
    if data[:6] in (b'GIF87a', b'GIF89a'):
        return 'image/gif'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'image/webp'
    if data[:4] == b'\x00\x00\x01\x00':
        return 'image/x-icon'
    head = data[:512].lstrip().lower()
    if head.startswith(b'<?xml') or head.startswith(b'<svg') or b'<svg' in head:
        return 'image/svg+xml'
    return None


def _png_width(data):
    try:
        return struct.unpack('>I', data[16:20])[0]
    except Exception:
        return 0


# ---------- own pictures ----------
def parse_upload(value):
    """data:image/...;base64,... from the browser -> (mime, bytes) or error string."""
    m = re.match(r'^data:(image/(?:jpeg|png|webp));base64,([A-Za-z0-9+/=\s]+)$', (value or '').strip())
    if not m:
        return None, 'Imagine invalidă.'
    try:
        data = base64.b64decode(re.sub(r'\s', '', m.group(2)), validate=True)
    except Exception:
        return None, 'Imagine invalidă.'
    if len(data) > MAX_OWN:
        return None, 'Imaginea este prea mare.'
    mime = sniff(data)
    if mime not in ('image/jpeg', 'image/png', 'image/webp'):
        return None, 'Formatul imaginii nu este acceptat (JPG, PNG sau WebP).'
    return (mime, data), None


def get_own(db, email):
    r = db.execute('SELECT mime, data, updated FROM avatars WHERE email=?', ((email or '').lower(),)).fetchone()
    return (r['mime'], bytes(r['data']), r['updated']) if r else None


def save_own(db, email, mime, data):
    db.execute('INSERT INTO avatars (email, mime, data, updated) VALUES (?,?,?,?) '
               'ON CONFLICT(email) DO UPDATE SET mime=excluded.mime, data=excluded.data, updated=excluded.updated',
               (email.lower(), mime, sqlite3.Binary(data), int(time.time())))
    db.commit()


def delete_own(db, email):
    db.execute('DELETE FROM avatars WHERE email=?', (email.lower(),))
    db.commit()


def versions(db, emails):
    """{email: updated} for the addresses that have an own picture (cache-busting in URLs)."""
    emails = [e.lower() for e in emails if e]
    if not emails:
        return {}
    out = {}
    for i in range(0, len(emails), 500):
        chunk = emails[i:i + 500]
        for r in db.execute('SELECT email, updated FROM avatars WHERE email IN (%s)' % ','.join('?' * len(chunk)), chunk):
            out[r['email']] = r['updated']
    return out


# ---------- remote pictures ----------
def _cache():
    con = sqlite3.connect(CACHE_DB, timeout=10)
    con.execute('CREATE TABLE IF NOT EXISTS cache (k TEXT PRIMARY KEY, mime TEXT, data BLOB, fetched INTEGER)')
    return con


def _public_host(host):
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except Exception:
        return False
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            return False
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return False
    return bool(infos)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None


def _get(url, limit=MAX_REMOTE, follow=True, timeout=4):
    """HTTPS GET with size limit; refuses private addresses (no SSRF through sender-controlled URLs)."""
    m = re.match(r'^https://([^/:?#]+)(?::\d+)?(/|$)', url or '', re.I)
    if not m or not _public_host(m.group(1)):
        return None
    handlers = [] if follow else [_NoRedirect()]
    opener = urllib.request.build_opener(*handlers)
    try:
        with opener.open(urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': 'image/*'}),
                         timeout=timeout) as r:
            if r.status != 200:
                return None
            data = r.read(limit + 1)
    except (urllib.error.URLError, OSError, ValueError):
        return None
    except Exception:
        return None
    return data if 0 < len(data) <= limit else None


def _txt(name):
    if dns is None:
        return []
    try:
        r = dns.resolver.Resolver()
        r.lifetime = 3
        return [b''.join(x.strings).decode(errors='replace') for x in r.resolve(name, 'TXT')]
    except Exception:
        return []


def _org(domain):
    parts = domain.split('.')
    if len(parts) >= 3 and parts[-2] in ('co', 'com', 'org', 'net', 'gov', 'edu', 'ac') and len(parts[-1]) == 2:
        return '.'.join(parts[-3:])
    return '.'.join(parts[-2:])


def bimi(domain):
    for d in dict.fromkeys((domain, _org(domain))):
        for t in _txt('default._bimi.' + d):
            if not t.lower().replace(' ', '').startswith('v=bimi1'):
                continue
            tags = dict((k.strip().lower(), v.strip()) for k, _, v in (p.partition('=') for p in t.split(';') if '=' in p))
            url = tags.get('l', '')
            if url.lower().startswith('https://'):
                data = _get(url, limit=64 * 1024, follow=False)
                if data and sniff(data) == 'image/svg+xml':
                    return 'image/svg+xml', data
            return None
    return None


def gravatar(email):
    h = hashlib.sha256(email.strip().lower().encode()).hexdigest()
    data = _get('https://gravatar.com/avatar/%s?s=160&d=404' % h)
    mime = sniff(data) if data else None
    return (mime, data) if mime in ('image/jpeg', 'image/png', 'image/gif', 'image/webp') else None


def site_icon(domain):
    if domain in FREEMAIL or _org(domain) in FREEMAIL:
        return None
    data = _get('https://www.google.com/s2/favicons?domain=%s&sz=128' % _org(domain))
    if not data or sniff(data) != 'image/png' or _png_width(data) < 32:
        return None  # missing or tiny icons look worse than initials
    return 'image/png', data


def remote(email):
    """Picture for an outside address, (mime, bytes) or None. Cached."""
    email = (email or '').strip().lower()
    if not re.match(r'^[^@\s]+@[a-z0-9.-]+\.[a-z]{2,}$', email):
        return None
    domain = email.rsplit('@', 1)[1]
    try:
        con = _cache()
    except Exception:
        con = None
    if con is not None:
        row = con.execute('SELECT mime, data, fetched FROM cache WHERE k=?', (email,)).fetchone()
        if row and row[2] + (TTL_HIT if row[0] else TTL_MISS) > time.time():
            con.close()
            return (row[0], bytes(row[1])) if row[0] else None
    if not _sem.acquire(timeout=6):
        if con is not None:
            con.close()
        return None
    try:
        found = bimi(domain) or gravatar(email) or site_icon(domain)
    finally:
        _sem.release()
    if con is not None:
        try:
            con.execute('INSERT OR REPLACE INTO cache (k, mime, data, fetched) VALUES (?,?,?,?)',
                        (email, found[0] if found else None, sqlite3.Binary(found[1]) if found else None, int(time.time())))
            con.commit()
            if int(time.time()) % 50 == 0:
                con.execute('DELETE FROM cache WHERE fetched < ?', (int(time.time()) - 30 * 86400,))
                con.commit()
        except Exception:
            pass
        con.close()
    return found
