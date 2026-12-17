"""MailPanel - webmail (IMAP + SMTP client)."""
import base64
import hashlib
import html
import imaplib
import math
import mimetypes
import plistlib
import re
import smtplib
import ssl
import time
import uuid
from datetime import datetime
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import formataddr, getaddresses, formatdate, make_msgid, parsedate_to_datetime
from functools import wraps
from urllib.parse import quote
from xml.sax.saxutils import escape as xesc

from cryptography.fernet import Fernet, InvalidToken
from flask import (Blueprint, render_template, request, session, redirect, url_for, flash, g,
                   abort, Response, jsonify)

import autoreply as ar
import avatars
import msginfo
import richtext
from common import (CONFIG, cfg, get_db, hash_password, verify_password, rate_limited, record_fail,
                    password_problem, new_csrf, normalize_domain)

bp = Blueprint('webmail', __name__)
FERNET = Fernet(CONFIG['fernet_key'].encode())
PER_PAGE = 50
PARSER = BytesParser(policy=policy.default)

SPECIAL_FLAGS = {'\\Sent': 'sent', '\\Trash': 'trash', '\\Drafts': 'drafts', '\\Junk': 'junk'}
SPECIAL_NAMES = {'sent': 'sent', 'sent items': 'sent', 'sent messages': 'sent', 'trash': 'trash',
                 'deleted items': 'trash', 'drafts': 'drafts', 'junk': 'junk', 'spam': 'junk'}
LABELS = {'inbox': 'Primite', 'sent': 'Trimise', 'drafts': 'Ciorne', 'trash': 'Coș de gunoi', 'junk': 'Spam'}
ORDER = {'inbox': 0, 'drafts': 1, 'sent': 2, 'junk': 3, 'trash': 4}

def _tls():
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE  # we only ever talk to 127.0.0.1
    return ctx

# ---------- IMAP modified UTF-7 (RFC 3501) ----------
def utf7_decode(s):
    out, i = [], 0
    while i < len(s):
        if s[i] == '&':
            j = s.find('-', i)
            if j < 0:
                out.append(s[i:])
                break
            if j == i + 1:
                out.append('&')
            else:
                b = s[i + 1:j].replace(',', '/')
                b += '=' * (-len(b) % 4)
                try:
                    out.append(base64.b64decode(b).decode('utf-16-be'))
                except Exception:
                    out.append(s[i:j + 1])
            i = j + 1
        else:
            out.append(s[i])
            i += 1
    return ''.join(out)

def utf7_encode(s):
    out, buf = [], []

    def flush():
        if buf:
            b = base64.b64encode(''.join(buf).encode('utf-16-be')).decode().rstrip('=').replace('/', ',')
            out.append('&' + b + '-')
            buf.clear()
    for ch in s:
        if 0x20 <= ord(ch) <= 0x7e:
            flush()
            out.append('&-' if ch == '&' else ch)
        else:
            buf.append(ch)
    flush()
    return ''.join(out)

def q(name):
    return '"' + name.replace('\\', '\\\\').replace('"', '\\"') + '"'

LIST_RE = re.compile(rb'^\((?P<flags>[^)]*)\) (?P<delim>"(?:[^"\\]|\\.)*"|NIL) (?P<name>.+)$')

def hget(msg, name):
    try:
        v = msg.get(name)
        return str(v).strip() if v is not None else ''
    except Exception:
        try:
            raw = msg.get_all(name, failobj=[''])
            return str(raw[0])
        except Exception:
            return ''

def addrs(*fields):
    """getaddresses() on each non-empty field separately (patched stdlib rejects empty parts)."""
    out = []
    for f in fields:
        f = (f or '').replace(';', ',').strip().strip(',').strip()
        if not f:
            continue
        for part in getaddresses([f]):
            if part[1]:
                out.append(part)
    return out

def short_addr(value):
    addrs_ = addrs(value)
    names = [(n or a) for n, a in addrs_ if (n or a)]
    return ', '.join(names) or value

def fmt_date(dt, full=False):
    if not dt:
        return ''
    try:
        local = dt.astimezone()
    except Exception:
        local = dt
    if full:
        return local.strftime('%d.%m.%Y %H:%M')
    now = datetime.now().astimezone()
    if local.date() == now.date():
        return local.strftime('%H:%M')
    if local.year == now.year:
        return local.strftime('%d.%m')
    return local.strftime('%d.%m.%Y')

def parse_date(value):
    try:
        return parsedate_to_datetime(value) if value else None
    except Exception:
        return None

class Mailbox:
    def __init__(self, user, password):
        self.c = imaplib.IMAP4_SSL('127.0.0.1', 993, ssl_context=_tls(), timeout=60)
        self.c.login(user, password)
        self._folders = None

    def close(self):
        try:
            self.c.logout()
        except Exception:
            pass

    # ---- folders ----
    def folders(self):
        if self._folders is not None:
            return self._folders
        typ, data = self.c.list()
        out = []
        for item in data or []:
            if item is None:
                continue
            literal = None
            if isinstance(item, tuple):
                item, literal = item
            m = LIST_RE.match(item.rstrip())
            if not m:
                continue
            name = literal if literal is not None else m.group('name')
            if name.startswith(b'"') and name.endswith(b'"'):
                name = re.sub(rb'\\(.)', rb'\1', name[1:-1])
            flags = m.group('flags').decode(errors='replace').split()
            if any(f.lower() in ('\\noselect', '\\nonexistent') for f in flags):
                continue
            raw = name.decode('ascii', 'replace')
            special = None
            if raw.upper() == 'INBOX':
                special = 'inbox'
            else:
                for f in flags:
                    if f in SPECIAL_FLAGS:
                        special = SPECIAL_FLAGS[f]
                if not special:
                    special = SPECIAL_NAMES.get(raw.lower())
            out.append({'raw': raw, 'name': utf7_decode(raw), 'special': special})
        # only one folder per special role
        seen = set()
        for f in out:
            if f['special'] and f['special'] in seen:
                f['special'] = None
            elif f['special']:
                seen.add(f['special'])
        for f in out:
            f['label'] = LABELS.get(f['special'], f['name']) if f['special'] else f['name']
        out.sort(key=lambda f: (ORDER.get(f['special'], 9), f['name'].lower()))
        self._folders = out
        return out

    def special(self, kind):
        for f in self.folders():
            if f['special'] == kind:
                return f['raw']
        name = {'sent': 'Sent', 'trash': 'Trash', 'drafts': 'Drafts', 'junk': 'Junk'}[kind]
        try:
            self.c.create(q(name))
            self.c.subscribe(q(name))
        except Exception:
            pass
        self._folders = None
        return name

    def folder(self, raw):
        for f in self.folders():
            if f['raw'] == raw:
                return f
        return None

    def status(self, raw):
        try:
            typ, data = self.c.status(q(raw), '(MESSAGES UNSEEN)')
            txt = b' '.join(x if isinstance(x, bytes) else b' '.join(x) for x in data if x)
            m1 = re.search(rb'MESSAGES (\d+)', txt)
            m2 = re.search(rb'UNSEEN (\d+)', txt)
            return int(m1.group(1)) if m1 else 0, int(m2.group(1)) if m2 else 0
        except Exception:
            return 0, 0

    def state(self, raw):
        """Change signature of a folder: count, next uid, unseen, modseq (flag changes)."""
        for items in ('(MESSAGES UIDNEXT UNSEEN HIGHESTMODSEQ)', '(MESSAGES UIDNEXT UNSEEN)'):
            try:
                typ, data = self.c.status(q(raw), items)
            except imaplib.IMAP4.error:
                continue
            if typ != 'OK':
                continue
            txt = b' '.join(x if isinstance(x, bytes) else b' '.join(x) for x in data if x).decode(errors='replace')
            vals = dict((k, int(v)) for k, v in re.findall(r'(MESSAGES|UIDNEXT|UNSEEN|HIGHESTMODSEQ) (\d+)', txt))
            return vals
        return {}

    def quota(self):
        try:
            typ, data = self.c.getquotaroot('INBOX')
            m = re.search(r'STORAGE (\d+) (\d+)', repr(data))
            if m:
                used, limit = int(m.group(1)) * 1024, int(m.group(2)) * 1024
                return {'used': used, 'limit': limit, 'pct': min(100, round(used * 100 / limit)) if limit else 0}
        except Exception:
            pass
        return None

    # ---- messages ----
    def select(self, raw, readonly=False):
        typ, data = self.c.select(q(raw), readonly=readonly)
        if typ != 'OK':
            abort(404, 'Dosarul nu există.')

    def search(self, raw, query=None):
        self.select(raw, readonly=True)
        if query:
            self.c.literal = query.encode('utf-8')
            typ, data = self.c.uid('SEARCH', 'CHARSET', 'UTF-8', 'TEXT')
        else:
            typ, data = self.c.uid('SEARCH', 'ALL')
        uids = [int(x) for x in (data[0] or b'').split()] if typ == 'OK' else []
        uids.sort(reverse=True)
        return uids

    def headers(self, uids):
        if not uids:
            return []
        typ, data = self.c.uid('FETCH', ','.join(map(str, uids)),
                               '(UID FLAGS RFC822.SIZE INTERNALDATE BODY.PEEK[HEADER.FIELDS '
                               '(FROM TO CC SUBJECT DATE CONTENT-TYPE RETURN-PATH RECEIVED RECEIVED-SPF '
                               'AUTHENTICATION-RESULTS DELIVERED-TO X-ORIGINAL-TO)])')
        host = cfg().get('hostname', '')
        res = {}
        for item in data or []:
            if not isinstance(item, tuple):
                continue
            meta, hdr = item
            mu = re.search(rb'UID (\d+)', meta)
            if not mu:
                continue
            uid = int(mu.group(1))
            mf = re.search(rb'FLAGS \(([^)]*)\)', meta)
            ms = re.search(rb'RFC822\.SIZE (\d+)', meta)
            mi = re.search(rb'INTERNALDATE "([^"]+)"', meta)
            flags = mf.group(1).decode().split() if mf else []
            try:
                h = PARSER.parsebytes(hdr, headersonly=True)
            except Exception:
                h = {}
            dt = parse_date(hget(h, 'Date')) if h else None
            if not dt and mi:
                try:
                    dt = datetime.strptime(mi.group(1).decode(), '%d-%b-%Y %H:%M:%S %z')
                except ValueError:
                    dt = None
            ctype = hget(h, 'Content-Type').lower() if h else ''
            fa = addrs(hget(h, 'From')) if h else []
            ta = addrs(hget(h, 'To')) if h else []
            try:
                ok = bool(h) and msginfo.trusted(h, host)
            except Exception:
                ok = False
            res[uid] = {
                'from_addr': fa[0][1].lower() if fa else '',
                'from_name': (fa[0][0] or fa[0][1]) if fa else '',
                'to_addr': ta[0][1].lower() if ta else '',
                'to_name': (ta[0][0] or ta[0][1]) if ta else '',
                'trusted': ok,
                'rcpts': [a.lower() for _, a in addrs(hget(h, 'To'), hget(h, 'Cc'), hget(h, 'Delivered-To'),
                                                     hget(h, 'X-Original-To'))] if h else [],
                'uid': uid,
                'subject': (hget(h, 'Subject') if h else '') or '(fără subiect)',
                'from': short_addr(hget(h, 'From')) if h else '',
                'to': short_addr(hget(h, 'To')) if h else '',
                'date': fmt_date(dt),
                'date_full': fmt_date(dt, True),
                'size': int(ms.group(1)) if ms else 0,
                'seen': '\\Seen' in flags,
                'flagged': '\\Flagged' in flags,
                'answered': '\\Answered' in flags,
                'attach': 'multipart/mixed' in ctype,
            }
        return [res[u] for u in uids if u in res]

    def fetch(self, raw, uid):
        self.select(raw)
        typ, data = self.c.uid('FETCH', str(uid), '(FLAGS BODY.PEEK[])')
        for item in data or []:
            if isinstance(item, tuple):
                mf = re.search(rb'FLAGS \(([^)]*)\)', item[0])
                return item[1], (mf.group(1).decode().split() if mf else [])
        abort(404, 'Mesajul nu există (poate a fost mutat sau șters).')

    def set_flag(self, raw, uids, flag, on=True):
        if not uids:
            return
        self.select(raw)
        self.c.uid('STORE', ','.join(map(str, uids)), '+FLAGS' if on else '-FLAGS', '(%s)' % flag)

    def move(self, raw, uids, target):
        if not uids or raw == target:
            return
        self.select(raw)
        s = ','.join(map(str, uids))
        try:
            typ, _ = self.c.uid('MOVE', s, q(target))
            if typ == 'OK':
                return
        except imaplib.IMAP4.error:
            pass
        typ, _ = self.c.uid('COPY', s, q(target))
        if typ == 'OK':
            self.c.uid('STORE', s, '+FLAGS', '(\\Deleted)')
            self.c.expunge()

    def delete(self, raw, uids):
        if not uids:
            return
        f = self.folder(raw)
        if f and f['special'] in ('trash', 'junk'):
            self.select(raw)
            s = ','.join(map(str, uids))
            self.c.uid('STORE', s, '+FLAGS', '(\\Deleted)')
            self.c.expunge()
        else:
            self.move(raw, uids, self.special('trash'))

    def append(self, raw, flags, data):
        self.c.append(q(raw), flags, imaplib.Time2Internaldate(time.time()), data)

# ---------- message parsing ----------
def part_text(part):
    try:
        return part.get_content()
    except Exception:
        payload = part.get_payload(decode=True) or b''
        return payload.decode(part.get_content_charset() or 'utf-8', 'replace')

def extract(msg):
    res = {'html': None, 'text': None, 'attachments': [], 'cids': {}}
    for i, part in enumerate(msg.walk()):
        if part.is_multipart():
            continue
        ctype = part.get_content_type()
        disp = part.get_content_disposition()
        fname = None
        try:
            fname = part.get_filename()
        except Exception:
            pass
        cid = (part.get('Content-ID') or '').strip().strip('<>')
        if ctype.startswith('image/') and cid and disp != 'attachment':
            res['cids'][cid] = part
            continue
        if disp == 'attachment' or (fname and ctype not in ('text/plain', 'text/html')) or \
                (ctype not in ('text/plain', 'text/html')):
            payload = part.get_payload(decode=True) or b''
            res['attachments'].append({'index': i, 'filename': fname or 'atasament-%d%s' % (
                i, mimetypes.guess_extension(ctype) or '.bin'), 'type': ctype, 'size': len(payload)})
            continue
        if ctype == 'text/html' and res['html'] is None:
            res['html'] = part_text(part)
        elif ctype == 'text/plain' and res['text'] is None:
            res['text'] = part_text(part)
    return res

def html_to_text(h):
    h = re.sub(r'(?is)<(script|style|head)[^>]*>.*?</\1>', '', h or '')
    h = re.sub(r'(?i)<br\s*/?>', '\n', h)
    h = re.sub(r'(?i)</(p|div|tr|h\d|li|blockquote)>', '\n', h)
    h = re.sub(r'<[^>]+>', '', h)
    h = html.unescape(h)
    return re.sub(r'\n{3,}', '\n\n', h).strip()

def message_info(msg):
    parts = extract(msg)
    dt = parse_date(hget(msg, 'Date'))
    return {
        'subject': hget(msg, 'Subject') or '(fără subiect)',
        'from': hget(msg, 'From'),
        'to': hget(msg, 'To'),
        'cc': hget(msg, 'Cc'),
        'reply_to': hget(msg, 'Reply-To'),
        'date_full': fmt_date(dt, True),
        'attachments': parts['attachments'],
        'remote_images': bool(parts['html'] and re.search(r'(?i)(src|background)\s*=\s*["\']?https?:', parts['html'])),
        'parts': parts,
    }

# ---------- auth ----------
def credentials():
    if 'wm_user' not in session:
        return None
    try:
        return session['wm_user'], FERNET.decrypt(session['wm_pw'].encode()).decode()
    except (InvalidToken, KeyError, ValueError):
        return None

def login_required(view):
    @wraps(view)
    def wrapper(*a, **kw):
        cred = credentials()
        if not cred:
            return redirect(url_for('webmail.login'))
        try:
            g.mb = Mailbox(*cred)
        except Exception:
            session.pop('wm_user', None)
            session.pop('wm_pw', None)
            flash('Sesiunea a expirat sau parola a fost schimbată. Autentifică-te din nou.', 'error')
            return redirect(url_for('webmail.login'))
        try:
            return view(*a, **kw)
        finally:
            g.mb.close()
    return wrapper

def sidebar(current):
    folders = []
    for f in g.mb.folders():
        total, unseen = g.mb.status(f['raw'])
        folders.append(dict(f, unseen=unseen, total=total))
    row = my_row()
    me = session.get('wm_user')
    return {'folders': folders, 'quota': g.mb.quota(), 'cur': current, 'me': me,
            'me_avatar': avatar_url(me, True, avatars.versions(get_db(), [me]), local_only=True),
            'me_color': av_color(me or ''), 'me_name': (row['name'] if row else '') or me,
            'ar_on': bool(row) and (ar.state(row)['on'] or bool(row['fwd_to']))}

@bp.route('/')
def index():
    return redirect(url_for('webmail.mailbox') if credentials() else url_for('webmail.login'))

@bp.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        pw = request.form.get('password', '')
        if rate_limited('webmail'):
            flash('Prea multe încercări eșuate. Încearcă din nou peste 15 minute.', 'error')
            return render_template('wm_login.html', email=email), 429
        try:
            Mailbox(email, pw).close()
        except Exception:
            record_fail('webmail')
            row = get_db().execute('SELECT m.password, m.status, d.active FROM mailboxes m JOIN domains d '
                                   'ON d.id=m.domain_id WHERE m.email=?', (email,)).fetchone()
            if row and verify_password(pw, row['password']) and (row['status'] != 'active' or not row['active']):
                flash('Contul tău este suspendat. Contactează administratorul.', 'error')
            else:
                flash('Adresă de email sau parolă greșită.', 'error')
            return render_template('wm_login.html', email=email)
        session['wm_user'] = email
        session['wm_pw'] = FERNET.encrypt(pw.encode()).decode()
        session.permanent = True
        new_csrf()
        return redirect(url_for('webmail.mailbox'))
    if credentials():
        return redirect(url_for('webmail.mailbox'))
    return render_template('wm_login.html', email='')

@bp.route('/logout', methods=['POST'])
def logout():
    session.pop('wm_user', None)
    session.pop('wm_pw', None)
    return redirect(url_for('webmail.login'))

# ---------- views ----------
@bp.route('/mail')
@login_required
def mailbox():
    f = request.args.get('f', 'INBOX')
    qs = request.args.get('q', '').strip()[:200]
    page = max(1, request.args.get('p', 1, type=int))
    uids = g.mb.search(f, qs or None)
    pages = max(1, math.ceil(len(uids) / PER_PAGE))
    page = min(page, pages)
    msgs = g.mb.headers(uids[(page - 1) * PER_PAGE:page * PER_PAGE])
    sb = sidebar(f)
    fo = g.mb.folder(f) or {'label': utf7_decode(f), 'special': None}
    decorate(msgs, fo['special'])
    return render_template('wm_list.html', msgs=msgs, total=len(uids), page=page, pages=pages, q=qs,
                           folder=f, flabel=fo['label'], fspecial=fo['special'], sig=folder_sig(f),
                           maxuid=max(uids) if uids else 0, **sb)


def folder_sig(raw):
    st = g.mb.state(raw)
    return '%d-%d-%d-%d' % (st.get('MESSAGES', 0), st.get('UIDNEXT', 0), st.get('UNSEEN', 0), st.get('HIGHESTMODSEQ', 0))


@bp.route('/api/state')
def api_state():
    """Live refresh (polled every few seconds): unread counters and, when the folder changed, new rows."""
    cred = credentials()
    if not cred:
        return jsonify({'auth': False}), 401
    try:
        g.mb = Mailbox(*cred)
    except Exception:
        return jsonify({'auth': False}), 401
    try:
        out = {'auth': True}
        f = request.args.get('f', '')
        if f and request.args.get('list') == '1' and g.mb.folder(f):
            sig = folder_sig(f)
            out['sig'] = sig
            if sig != request.args.get('sig', ''):
                page = max(1, request.args.get('p', 1, type=int))
                uids = g.mb.search(f)
                pages = max(1, math.ceil(len(uids) / PER_PAGE))
                page = min(page, pages)
                msgs = g.mb.headers(uids[(page - 1) * PER_PAGE:page * PER_PAGE])
                fo = g.mb.folder(f)
                decorate(msgs, fo['special'])
                since = request.args.get('since', 0, type=int)
                out.update(total=len(uids), maxuid=max(uids) if uids else 0, html=render_template(
                    '_msglist.html', msgs=msgs, folder=f, fspecial=fo['special'], q='', since=since))
                if since and fo['special'] == 'inbox':
                    out['new'] = [{'from': m['from'], 'subject': m['subject'], 'uid': m['uid'],
                                   'url': url_for('webmail.read', f=f, uid=m['uid'])}
                                  for m in msgs if m['uid'] > since and not m['seen']][:5]
        # counters last, so they are never older than the list above
        counts = {}
        for fo in g.mb.folders():
            counts[fo['raw']] = g.mb.status(fo['raw'])[1]
        out.update(unseen=counts, inbox=counts.get('INBOX', 0))
        resp = jsonify(out)
        resp.headers['Cache-Control'] = 'no-store'
        return resp
    finally:
        g.mb.close()

@bp.route('/read')
@login_required
def read():
    f = request.args.get('f', 'INBOX')
    uid = request.args.get('uid', type=int) or abort(404)
    raw, flags = g.mb.fetch(f, uid)
    if '\\Seen' not in flags:
        g.mb.set_flag(f, [uid], '\\Seen', True)
    msg = PARSER.parsebytes(raw)
    info = message_info(msg)
    fo = g.mb.folder(f) or {'special': None}
    fa = addrs(info['from'])
    addr = fa[0][1].lower() if fa else ''
    try:
        ok = msginfo.trusted(msg, cfg().get('hostname', ''))
    except Exception:
        ok = False
    info['from_addr'] = addr
    info['av_color'] = av_color(addr or info['from'])
    info['av_initial'] = initial((fa[0][0] or fa[0][1]) if fa else info['from'])
    info['avatar'] = avatar_url(addr, ok, avatars.versions(get_db(), [addr]))
    info['via'] = via_alias([a.lower() for _, a in addrs(info['to'], info['cc'], hget(msg, 'Delivered-To'),
                                                          hget(msg, 'X-Original-To'))])
    return render_template('wm_read.html', m=info, uid=uid, folder=f, fspecial=fo['special'],
                           img=request.args.get('img') == '1', **sidebar(f))


@bp.route('/details')
@login_required
def details():
    """Origin / authenticity panel for one message (HTML fragment, loaded by the read view)."""
    f = request.args.get('f', 'INBOX')
    uid = request.args.get('uid', type=int) or abort(404)
    raw, _ = g.mb.fetch(f, uid)
    msg = PARSER.parsebytes(raw)
    try:
        info = msginfo.analyze(msg, raw, cfg().get('hostname', ''))
    except Exception:
        abort(500)
    resp = Response(render_template('_details.html', d=info, size=len(raw), folder=f, uid=uid))
    resp.headers['Cache-Control'] = 'private, max-age=300'
    return resp

@bp.route('/body')
@login_required
def body():
    f = request.args.get('f', 'INBOX')
    uid = request.args.get('uid', type=int) or abort(404)
    img = request.args.get('img') == '1'
    raw, _ = g.mb.fetch(f, uid)
    parts = extract(PARSER.parsebytes(raw))
    style = BODY_CSS
    if parts['html']:
        h = parts['html']
        for cid, part in parts['cids'].items():
            data = part.get_payload(decode=True) or b''
            if len(data) < 5 * 1024 * 1024:
                h = h.replace('cid:' + cid, 'data:%s;base64,%s' % (part.get_content_type(),
                                                                    base64.b64encode(data).decode()))
        designed = bool(re.search(r'(?i)bgcolor\s*=|background(-color)?\s*:\s*(?!transparent|none|inherit|#fff\b|#ffffff|white)'
                                  r'|<table[^>]*width\s*=\s*["\']?(?:[5-9]\d\d|100%)', h))
        doc = ('<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
               '<base target="_blank">%s</head><body class="html %s">%s</body></html>'
               % (style, 'designed' if designed else 'simple', h))
    else:
        doc = ('<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
               '<base target="_blank">%s</head><body class="text"><div class="t">%s</div></body></html>'
               % (style, text_to_html(parts['text'] or '')))
    resp = Response(doc, mimetype='text/html')
    src = 'data: https: http:' if img else 'data:'
    # no scripts, no forms, no plugins; the iframe itself is sandboxed without allow-scripts
    resp.headers['Content-Security-Policy'] = (
        "default-src 'none'; img-src %s; style-src 'unsafe-inline'%s; font-src data:%s; "
        "form-action 'none'; frame-ancestors 'self'" % (src, ' https: http:' if img else '', ' https:' if img else ''))
    resp.headers['Cache-Control'] = 'private, no-store'
    return resp

BODY_CSS = '''<style>
html,body{height:auto!important;min-height:0!important}
body{margin:0;padding:22px 26px;background:#fff;color:#1f2937;font:14.5px/1.65 -apple-system,"Segoe UI",Roboto,
  "Helvetica Neue",Arial,sans-serif;word-wrap:break-word;overflow-wrap:anywhere;-webkit-text-size-adjust:100%}
body.html{padding:18px}
img{max-width:100%;height:auto}
a{color:#4f46e5}
pre{white-space:pre-wrap}
.t{max-width:78ch;white-space:pre-wrap}
.t p{margin:0 0 .9em}
blockquote,.gmail_quote{margin:.6em 0;padding:.1em 0 .1em 14px;border-left:3px solid #c7d2fe;color:#4b5563}
blockquote blockquote{border-left-color:#e5e7eb}
body::after{content:"";display:table;clear:both}
/* dark theme (class set by the webmail page; designed newsletters keep their own light design) */
html.dark{color-scheme:dark}
html.dark body.text,html.dark body.simple{background:#111622;color:#dbe2ee}
html.dark body.simple a,html.dark body.text a{color:#a5b4fc!important}
html.dark body.simple blockquote,html.dark body.text blockquote,html.dark .gmail_quote{border-left-color:#4f46e5;color:#b6c0d2}
html.dark body.simple blockquote blockquote,html.dark body.text blockquote blockquote{border-left-color:#334155}
html.dark .sig,html.dark .mp-signature{color:#8f9bb3;border-top-color:#273044}
html.dark details.q>summary{background:#1e1b4b;color:#c7d2fe}
html.dark body.simple hr{border-color:#334155}
html.dark body.simple img{opacity:.92}
details.q{margin:.4em 0}
details.q>summary{display:inline-block;cursor:pointer;list-style:none;padding:0 10px;border-radius:99px;
  background:#eef2ff;color:#4f46e5;font-size:12px;font-weight:600;line-height:20px;letter-spacing:.1em}
details.q>summary::-webkit-details-marker{display:none}
.sig{color:#6b7280;margin-top:1.2em;padding-top:.8em;border-top:1px solid #e5e7eb;font-size:13.5px}
</style>'''

URL_RE = re.compile(r'(https?://[^\s<>"\']+[^\s<>"\'.,;:!?)\]])|([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})')


def _linkify(line):
    out, pos = [], 0
    for m in URL_RE.finditer(line):
        out.append(html.escape(line[pos:m.start()]))
        if m.group(1):
            out.append('<a href="%s">%s</a>' % (html.escape(m.group(1)), html.escape(m.group(1))))
        else:
            out.append('<a href="mailto:%s">%s</a>' % (html.escape(m.group(2)), html.escape(m.group(2))))
        pos = m.end()
    out.append(html.escape(line[pos:]))
    return ''.join(out)


def _render_lines(lines, depth=0):
    out, i = [], 0
    while i < len(lines):
        if lines[i].startswith('>'):
            j = i
            while j < len(lines) and (lines[j].startswith('>') or (not lines[j].strip() and j + 1 < len(lines)
                                                                    and lines[j + 1].startswith('>'))):
                j += 1
            inner = [re.sub(r'^> ?', '', x) for x in lines[i:j]]
            quote = '<blockquote>%s</blockquote>' % _render_lines(inner, depth + 1)
            out.append('<details class="q"><summary title="Arată textul citat">&middot;&middot;&middot;</summary>%s</details>'
                       % quote if depth == 0 else quote)
            i = j
        else:
            j = i
            while j < len(lines) and not lines[j].startswith('>'):
                j += 1
            out.append('\n'.join(_linkify(x) for x in lines[i:j]))
            i = j
    return ''.join(out)


def text_to_html(text):
    """Plain-text mail -> readable HTML: links, collapsible quotes, dimmed signature."""
    lines = text.replace('\r\n', '\n').replace('\r', '\n').rstrip().split('\n')
    sig = []
    for k, line in enumerate(lines):
        if line in ('-- ', '--') and len(lines) - k <= 25:
            lines, sig = lines[:k], lines[k + 1:]
            break
    body = _render_lines(lines).strip('\n')
    if sig:
        body += '<div class="sig">%s</div>' % '\n'.join(_linkify(x) for x in sig)
    return body


def download_name(fn):
    ascii_fn = re.sub(r'[^A-Za-z0-9._-]+', '_', fn) or 'fisier'
    return "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (ascii_fn, quote(fn))

@bp.route('/att')
@login_required
def attachment():
    f = request.args.get('f', 'INBOX')
    uid = request.args.get('uid', type=int) or abort(404)
    idx = request.args.get('i', type=int)
    raw, _ = g.mb.fetch(f, uid)
    msg = PARSER.parsebytes(raw)
    for a in extract(msg)['attachments']:
        if a['index'] == idx:
            part = list(msg.walk())[idx]
            return Response(part.get_payload(decode=True) or b'', mimetype='application/octet-stream',
                            headers={'Content-Disposition': download_name(a['filename'])})
    abort(404, 'Atașamentul nu există.')

@bp.route('/source')
@login_required
def source():
    f = request.args.get('f', 'INBOX')
    uid = request.args.get('uid', type=int) or abort(404)
    raw, _ = g.mb.fetch(f, uid)
    return Response(raw, mimetype='application/octet-stream',
                    headers={'Content-Disposition': download_name('mesaj-%d.eml' % uid)})

@bp.route('/action', methods=['POST'])
@login_required
def action():
    f = request.form.get('f', 'INBOX')
    uids = [int(u) for u in request.form.getlist('uid') if u.isdigit()]
    op = request.form.get('op', '')
    back = request.form.get('back') or ''
    if not back.startswith('/') or back.startswith('//'):
        back = url_for('webmail.mailbox', f=f)
    if not uids:
        flash('Nu ai selectat niciun mesaj.', 'error')
        return redirect(back)
    if op == 'delete':
        g.mb.delete(f, uids)
    elif op in ('read', 'unread'):
        g.mb.set_flag(f, uids, '\\Seen', op == 'read')
    elif op in ('flag', 'unflag'):
        g.mb.set_flag(f, uids, '\\Flagged', op == 'flag')
    elif op == 'spam':
        g.mb.move(f, uids, g.mb.special('junk'))
    elif op == 'notspam':
        g.mb.move(f, uids, 'INBOX')
    elif op == 'move':
        target = request.form.get('target', '')
        if g.mb.folder(target):
            g.mb.move(f, uids, target)
    if op in ('delete', 'spam', 'notspam', 'move') and request.form.get('from_read'):
        back = url_for('webmail.mailbox', f=f)
    if op == 'unread' and request.form.get('from_read'):
        back = url_for('webmail.mailbox', f=f)
    return redirect(back)

def my_row():
    return get_db().execute('SELECT * FROM mailboxes WHERE email=?', (session['wm_user'],)).fetchone()


# ---------- pictures, aliases ----------
def av_color(key):
    h = int(hashlib.md5((key or '').lower().encode()).hexdigest()[:6], 16) % 360
    return 'hsl(%d 55%% 47%%)' % h


def initial(name):
    name = re.sub(r'["\'<>]', '', name or '').strip()
    for ch in name:
        if ch.isalnum():
            return ch.upper()
    return '?'


def avatar_url(email, trusted, vers, local_only=False):
    """URL of a sender picture, or '' (initials only)."""
    if not email or not trusted:
        return ''  # unproven sender: never show a picture (not even a local user's) on a possible fake
    if email in vers:
        return url_for('webmail.avatar', e=email, v=vers[email])
    if local_only:
        return ''
    return url_for('webmail.avatar', e=email, t=1)


def my_aliases():
    """Aliases that deliver to the logged-in user: [{'source', 'name', 'catchall'}]."""
    if 'aliases' not in g:
        me = session.get('wm_user', '').lower()
        out = []
        for r in get_db().execute('SELECT source, destination, name FROM aliases WHERE active=1'):
            dests = [x.strip().lower() for x in re.split(r'[\s,;]+', r['destination']) if x.strip()]
            if me in dests and r['source'].lower() != me:
                out.append({'source': r['source'].lower(), 'name': r['name'],
                            'catchall': r['source'].startswith('@')})
        g.aliases = out
    return g.aliases


def via_alias(rcpts):
    """The alias a message reached us through (exact address first, then a named catch-all)."""
    me = session.get('wm_user', '').lower()
    if me in rcpts and not any(a['source'] in rcpts for a in my_aliases() if not a['catchall']):
        return None
    for a in my_aliases():
        if not a['catchall'] and a['source'] in rcpts:
            return {'name': a['name'] or a['source'], 'address': a['source']}
    for a in my_aliases():
        if a['catchall'] and a['name']:
            hit = next((r for r in rcpts if r.endswith(a['source']) and r != me), None)
            if hit:
                return {'name': a['name'], 'address': hit}
    return None


def decorate(msgs, special):
    """Pictures, colors and the alias label for the message list."""
    sent = special in ('sent', 'drafts')
    keys = [m['to_addr'] if sent else m['from_addr'] for m in msgs]
    vers = avatars.versions(get_db(), keys)
    for m, key in zip(msgs, keys):
        m['av_initial'] = initial(m['to_name'] if sent else m['from_name'])
        m['av_color'] = av_color(key)
        m['avatar'] = avatar_url(key, sent or m['trusted'], vers)
        m['via'] = None if sent else via_alias(m['rcpts'])


def _image(mime, data, max_age):
    resp = Response(data, mimetype=mime)
    resp.headers['Cache-Control'] = 'private, max-age=%d' % max_age
    resp.headers['Content-Security-Policy'] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    return resp


@bp.route('/avatar')
def avatar():
    """Picture of an address: own upload first; remote (BIMI, Gravatar, company icon) only with t=1."""
    if not credentials():
        return Response(status=401)
    email = request.args.get('e', '').strip().lower()[:254]
    db = get_db()
    own = avatars.get_own(db, email)
    if own:
        return _image(own[0], own[1], 30 * 86400 if request.args.get('v') else 300)
    miss = Response(status=404, headers={'Cache-Control': 'private, max-age=21600'})
    if request.args.get('t') != '1' or '@' not in email:
        return miss
    row = my_row()
    if row is not None and not row['remote_avatars']:
        return miss
    if db.execute('SELECT 1 FROM domains WHERE name=?', (email.rsplit('@', 1)[1],)).fetchone():
        return miss  # our own domains: only uploaded pictures
    found = avatars.remote(email)
    return _image(found[0], found[1], 86400) if found else miss


def from_choices(row):
    """Addresses the user may send as: own address + exact aliases that deliver to them."""
    me = session['wm_user']
    name = (row['name'] if row else '') or ''
    out = [{'value': me, 'label': formataddr((name, me)) if name else me}]
    for a in my_aliases():
        if not a['catchall']:
            out.append({'value': a['source'], 'label': formataddr((a['name'], a['source'])) if a['name'] else a['source'],
                        'name': a['name']})
    return out

@bp.route('/compose', methods=['GET', 'POST'])
@login_required
def compose():
    me = session['wm_user']
    row = my_row()
    sig = (row['signature'] if row else '') or ''
    if request.method == 'POST':
        return send(row)
    mode = request.args.get('mode', '')
    f = request.args.get('f', 'INBOX')
    uid = request.args.get('uid', type=int)
    d = {'to': request.args.get('to', ''), 'cc': '', 'bcc': '', 'subject': '', 'body': '', 'html': '',
         'in_reply_to': '', 'references': '', 'mode': mode, 'f': f, 'uid': uid or '', 'fwd': [], 'from': me}
    sig_block = ('\n\n-- \n' + sig) if sig else ''
    sig_html = ('<p><br></p><div class="mp-signature">-- <br>%s</div>' % richtext.text_to_html(sig)) if sig else ''
    if mode in ('reply', 'replyall', 'forward') and uid:
        raw, _ = g.mb.fetch(f, uid)
        msg = PARSER.parsebytes(raw)
        info = message_info(msg)
        via = via_alias([a.lower() for _, a in addrs(info['to'], info['cc'], hget(msg, 'Delivered-To'),
                                                      hget(msg, 'X-Original-To'))])
        if via and any(c['value'] == via['address'] for c in from_choices(row)):
            d['from'] = via['address']
        orig = info['parts']['text'] or html_to_text(info['parts']['html'])
        orig_html = (richtext.sanitize(richtext.body_of(info['parts']['html'])) if info['parts']['html']
                     else richtext.text_to_html(info['parts']['text'] or ''))
        subj = info['subject']
        if mode == 'forward':
            d['subject'] = subj if re.match(r'(?i)^fwd?:', subj) else 'Fwd: ' + subj
            d['body'] = '%s\n\n---------- Mesaj redirecționat ----------\nDe la: %s\nData: %s\nSubiect: %s\nCătre: %s\n\n%s' % (
                sig_block, info['from'], info['date_full'], subj, info['to'], orig)
            e = html.escape
            d['html'] = ('<p><br></p>%s<br><div class="gmail_quote">---------- Mesaj redirecționat ----------<br>'
                         'De la: %s<br>Data: %s<br>Subiect: %s<br>Către: %s<br><br>%s</div>'
                         % (sig_html, e(info['from']), e(info['date_full']), e(subj), e(info['to']), orig_html))
            d['fwd'] = info['attachments']
        else:
            d['subject'] = subj if re.match(r'(?i)^re:', subj) else 'Re: ' + subj
            d['to'] = info['reply_to'] or info['from']
            if mode == 'replyall':
                taken = {a.lower() for _, a in addrs(d['to'])} | {me}
                cc = []
                for n, a in addrs(info['to'], info['cc']):
                    if a and a.lower() not in taken:
                        taken.add(a.lower())
                        cc.append(formataddr((n, a)))
                d['cc'] = ', '.join(cc)
            mid = hget(msg, 'Message-ID')
            d['in_reply_to'] = mid
            d['references'] = (hget(msg, 'References') + ' ' + mid).strip()
            quoted = '\n'.join('> ' + line for line in orig.splitlines())
            said = ('Pe %s, %s a scris:' % (html.escape(info['date_full']), html.escape(info['from']))
                    if info['date_full'] else '%s a scris:' % html.escape(info['from']))
            d['body'] = '%s\n\n%s\n%s' % (sig_block, html.unescape(said), quoted)
            d['html'] = ('<p><br></p>%s<br><div class="gmail_quote"><div>%s</div>'
                         '<blockquote class="gmail_quote" style="margin:0 0 0 .8ex;border-left:2px solid #c7d2fe;'
                         'padding-left:1ex;color:#4b5563">%s</blockquote></div>'
                         % (sig_html, said, orig_html))
    else:
        d['body'] = sig_block
        d['html'] = sig_html
    return render_template('wm_compose.html', d=d, froms=from_choices(row), **sidebar(None))

def send(row):
    me, pw = credentials()
    form = request.form
    d = {k: form.get(k, '') for k in ('to', 'cc', 'bcc', 'subject', 'body', 'html', 'in_reply_to', 'references',
                                       'mode', 'f', 'uid', 'from')}
    froms = from_choices(row)
    choice = next((c for c in froms if c['value'] == d['from'].strip().lower()), froms[0])
    d['from'] = choice['value']
    d['html'] = richtext.sanitize(d['html'])
    is_html = form.get('format') == 'html' and d['html'].strip() != ''
    if not is_html:
        d['html'] = richtext.text_to_html(d['body'])
    d['fwd'] = []
    save_draft = bool(form.get('save_draft'))
    rcpts = list(dict.fromkeys(a for _, a in addrs(d['to'], d['cc'], d['bcc']) if '@' in a))
    if not rcpts and not save_draft:
        flash('Adaugă cel puțin un destinatar valid.', 'error')
        return render_template('wm_compose.html', d=d, froms=froms, **sidebar(None))

    m = EmailMessage()
    name = (row['name'] if row else '') or ''
    if choice['value'] != me:
        name = choice.get('name') or name
    sender = choice['value']
    m['From'] = formataddr((name, sender)) if name else sender
    for h in ('to', 'cc', 'bcc'):
        if d[h].strip():
            m[h.capitalize()] = d[h].strip()
    m['Subject'] = d['subject']
    m['Date'] = formatdate(localtime=True)
    m['Message-ID'] = make_msgid(domain=sender.split('@', 1)[1])
    if d['in_reply_to']:
        m['In-Reply-To'] = d['in_reply_to']
        m['References'] = d['references'] or d['in_reply_to']
    m['User-Agent'] = 'MailPanel Webmail'
    if is_html:
        clean = d['html']
        dom = me.split('@', 1)[1]
        markup, images = richtext.extract_images(clean, lambda: make_msgid(domain=dom)[1:-1])
        m.set_content(richtext.to_text(clean))
        m.add_alternative(richtext.WRAP % markup, subtype='html')
        if images:
            html_part = m.get_payload()[1]
            for cid, subtype, data in images:
                html_part.add_related(data, 'image', subtype, cid='<%s>' % cid, disposition='inline',
                                      filename='imagine-%s.%s' % (cid.split('@')[0][-6:], 'jpg' if subtype == 'jpeg' else subtype))
    else:
        m.set_content(d['body'].replace('\r\n', '\n'))

    def attach(data, ctype, filename):
        maintype, _, subtype = (ctype or 'application/octet-stream').partition('/')
        try:
            m.add_attachment(data, maintype=maintype, subtype=subtype or 'octet-stream', filename=filename)
        except Exception:
            m.add_attachment(data, maintype='application', subtype='octet-stream', filename=filename)

    for up in request.files.getlist('attachments'):
        if up and up.filename:
            attach(up.read(), up.mimetype or mimetypes.guess_type(up.filename)[0], up.filename)
    fwd = [int(x) for x in form.getlist('fwd') if x.isdigit()]
    if fwd and d['uid'].isdigit():
        raw, _ = g.mb.fetch(d['f'], int(d['uid']))
        orig = PARSER.parsebytes(raw)
        allp = list(orig.walk())
        for a in extract(orig)['attachments']:
            if a['index'] in fwd:
                attach(allp[a['index']].get_payload(decode=True) or b'', a['type'], a['filename'])

    if save_draft:
        g.mb.append(g.mb.special('drafts'), '(\\Draft \\Seen)', m.as_bytes())
        flash('Ciorna a fost salvată.', 'ok')
        return redirect(url_for('webmail.mailbox', f=g.mb.special('drafts')))

    try:
        s = smtplib.SMTP('127.0.0.1', 587, timeout=60)
        s.starttls(context=_tls())
        s.login(me, pw)
        s.send_message(m, from_addr=sender, to_addrs=rcpts)
        s.quit()
    except (smtplib.SMTPException, OSError) as e:
        flash('Mesajul NU a fost trimis: %s' % e, 'error')
        return render_template('wm_compose.html', d=d, froms=froms, **sidebar(None))
    try:
        g.mb.append(g.mb.special('sent'), '(\\Seen)', m.as_bytes())
        if d['mode'] in ('reply', 'replyall') and d['uid'].isdigit():
            g.mb.set_flag(d['f'], [int(d['uid'])], '\\Answered', True)
    except Exception:
        pass
    flash('Mesaj trimis către %s.' % ', '.join(rcpts), 'ok')
    return redirect(url_for('webmail.mailbox'))

@bp.route('/settings', methods=['GET', 'POST'])
@login_required
def settings():
    db = get_db()
    row = my_row()
    if request.method == 'POST':
        op = request.form.get('op')
        if op == 'profile' and row:
            db.execute('UPDATE mailboxes SET name=?, signature=? WHERE id=?',
                       (request.form.get('name', '').strip()[:100], request.form.get('signature', '')[:2000], row['id']))
            db.commit()
            flash('Profil salvat.', 'ok')
        elif op == 'password' and row:
            new = request.form.get('new', '')
            prob = password_problem(new)
            if not verify_password(request.form.get('current', ''), row['password']):
                flash('Parola curentă este greșită.', 'error')
            elif prob:
                flash(prob, 'error')
            elif new != request.form.get('confirm'):
                flash('Parolele nu coincid.', 'error')
            else:
                db.execute('UPDATE mailboxes SET password=? WHERE id=?', (hash_password(new), row['id']))
                db.commit()
                session['wm_pw'] = FERNET.encrypt(new.encode()).decode()
                flash('Parola a fost schimbată.', 'ok')
        elif op == 'avatar' and row:
            val, err = avatars.parse_upload(request.form.get('avatar', ''))
            if err:
                flash(err, 'error')
            else:
                avatars.save_own(db, row['email'], *val)
                flash('Poza de profil a fost salvată.', 'ok')
        elif op == 'avatar_delete' and row:
            avatars.delete_own(db, row['email'])
            flash('Poza de profil a fost ștearsă.', 'ok')
        elif op == 'remote_avatars' and row:
            db.execute('UPDATE mailboxes SET remote_avatars=? WHERE id=?', (1 if request.form.get('on') else 0, row['id']))
            db.commit()
            flash('Setare salvată.', 'ok')
        elif op == 'create_folder':
            name = request.form.get('name', '').strip()
            if not name or len(name) > 100 or any(c in name for c in '%*"\\/.') or any(ord(c) < 32 for c in name):
                flash('Nume de dosar invalid (nu folosi . / % * " \\).', 'error')
            else:
                typ, _ = g.mb.c.create(q(utf7_encode(name)))
                g.mb.c.subscribe(q(utf7_encode(name)))
                flash('Dosar creat.' if typ == 'OK' else 'Dosarul nu a putut fi creat.', 'ok' if typ == 'OK' else 'error')
        elif op == 'delete_folder':
            raw = request.form.get('raw', '')
            fo = g.mb.folder(raw)
            if fo and not fo['special']:
                g.mb.c.unsubscribe(q(raw))
                typ, _ = g.mb.c.delete(q(raw))
                flash('Dosar șters.' if typ == 'OK' else 'Dosarul nu a putut fi șters.', 'ok' if typ == 'OK' else 'error')
        return redirect(url_for('webmail.settings'))
    own = avatars.versions(db, [row['email']]) if row else {}
    return render_template('wm_settings.html', row=row, has_avatar=bool(own), **sidebar(None))


# ---------- auto-reply / forwarding ----------
@bp.route('/autoreply', methods=['GET', 'POST'])
@login_required
def autoreply():
    row = my_row()
    if not row:
        abort(404)
    if request.method == 'POST':
        values, err = ar.parse(request.form, row['email'])
        if err:
            flash(err, 'error')
            merged = dict(row)
            merged.update(values)
            merged['fwd_to'] = ' '.join(request.form.get('fwd_to', '').split())
            return render_template('wm_autoreply.html', row=merged, st=ar.state(row), **sidebar('_autoreply'))
        ok, out = ar.save(get_db(), row['id'], row['email'], values)
        if ok:
            flash('Setările au fost salvate.' + (' Răspunsul automat este pornit.' if values['ar_enabled'] else ''), 'ok')
        else:
            flash('Setările s-au salvat, dar filtrul nu a putut fi activat: %s' % out, 'error')
        return redirect(url_for('webmail.autoreply'))
    return render_template('wm_autoreply.html', row=row, st=ar.state(row), **sidebar('_autoreply'))


# ---------- connecting other mail apps ----------
def mail_host():
    return cfg().get('hostname') or request.host.split(':')[0]


@bp.route('/connect')
@login_required
def connect():
    return render_template('wm_connect.html', host=mail_host(), **sidebar('_connect'))


@bp.route('/connect/profile.mobileconfig')
@login_required
def mobileconfig():
    me = session['wm_user']
    row = my_row()
    host = mail_host()
    ident = 'mailpanel.' + '.'.join(reversed(host.split('.')))
    acct = {
        'EmailAccountDescription': me, 'EmailAccountName': (row['name'] if row else '') or me,
        'EmailAccountType': 'EmailTypeIMAP', 'EmailAddress': me,
        'IncomingMailServerAuthentication': 'EmailAuthPassword', 'IncomingMailServerHostName': host,
        'IncomingMailServerPortNumber': 993, 'IncomingMailServerUseSSL': True, 'IncomingMailServerUsername': me,
        'OutgoingMailServerAuthentication': 'EmailAuthPassword', 'OutgoingMailServerHostName': host,
        'OutgoingMailServerPortNumber': 465, 'OutgoingMailServerUseSSL': True, 'OutgoingMailServerUsername': me,
        'OutgoingPasswordSameAsIncomingPassword': True,
        'PayloadDescription': 'Cont de email ' + me, 'PayloadDisplayName': me,
        'PayloadIdentifier': ident + '.account.' + me, 'PayloadType': 'com.apple.mail.managed',
        'PayloadUUID': str(uuid.uuid5(uuid.NAMESPACE_URL, 'mailpanel-account:' + me)).upper(), 'PayloadVersion': 1,
        'PreventAppSheet': False, 'PreventMove': False, 'SMIMEEnabled': False,
    }
    prof = {
        'PayloadContent': [acct], 'PayloadDescription': 'Configurează automat adresa ' + me,
        'PayloadDisplayName': 'Email ' + me, 'PayloadIdentifier': ident + '.' + me,
        'PayloadOrganization': me.split('@', 1)[1], 'PayloadRemovalDisallowed': False,
        'PayloadType': 'Configuration',
        'PayloadUUID': str(uuid.uuid5(uuid.NAMESPACE_URL, 'mailpanel-profile:' + me)).upper(), 'PayloadVersion': 1,
    }
    resp = Response(plistlib.dumps(prof), mimetype='application/x-apple-aspen-config')
    resp.headers['Content-Disposition'] = 'attachment; filename="%s.mobileconfig"' % me.replace('@', '_at_')
    return resp


def _domain_from(email):
    email = (email or '').strip().lower()
    dom = normalize_domain(email.split('@', 1)[1]) if '@' in email else None
    if not dom:
        h = request.host.split(':')[0].lower()
        for p in ('autoconfig.', 'autodiscover.'):
            if h.startswith(p):
                h = h[len(p):]
        dom = normalize_domain(h)
    return dom or mail_host()


@bp.route('/mail/config-v1.1.xml')
@bp.route('/.well-known/autoconfig/mail/config-v1.1.xml')
def autoconfig():
    """Thunderbird / K-9 / FairEmail auto-configuration."""
    dom, host = xesc(_domain_from(request.args.get('emailaddress'))), xesc(mail_host())

    def srv(kind, tag, port, sock):
        return ('    <%sServer type="%s"><hostname>%s</hostname><port>%d</port><socketType>%s</socketType>'
                '<username>%%EMAILADDRESS%%</username><authentication>password-cleartext</authentication></%sServer>\n'
                % (tag, kind, host, port, sock, tag))
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<clientConfig version="1.1">\n'
           '  <emailProvider id="%s">\n    <domain>%s</domain>\n    <displayName>%s</displayName>\n'
           '    <displayShortName>%s</displayShortName>\n' % (dom, dom, dom, dom)
           + srv('imap', 'incoming', 993, 'SSL') + srv('imap', 'incoming', 143, 'STARTTLS')
           + srv('pop3', 'incoming', 995, 'SSL') + srv('pop3', 'incoming', 110, 'STARTTLS')
           + srv('smtp', 'outgoing', 465, 'SSL') + srv('smtp', 'outgoing', 587, 'STARTTLS')
           + '  </emailProvider>\n</clientConfig>\n')
    return Response(xml, mimetype='application/xml')


@bp.route('/autodiscover/autodiscover.xml', methods=['GET', 'POST'])
@bp.route('/Autodiscover/Autodiscover.xml', methods=['GET', 'POST'])
def autodiscover():
    """Outlook (POX autodiscover)."""
    body = request.get_data(as_text=True)[:10000] if request.method == 'POST' else ''
    m = re.search(r'<EMailAddress>\s*([^<\s]+)\s*</EMailAddress>', body, re.I)
    email = (m.group(1) if m else request.args.get('email', '')).strip().lower()
    if not re.match(r'^[a-z0-9._+-]+@[a-z0-9.-]+$', email):
        email = ''
    host = xesc(mail_host())

    def proto(kind, port):
        return ('      <Protocol><Type>%s</Type><Server>%s</Server><Port>%d</Port><DomainRequired>off</DomainRequired>'
                '<LoginName>%s</LoginName><SPA>off</SPA><SSL>on</SSL><AuthRequired>on</AuthRequired></Protocol>\n'
                % (kind, host, port, xesc(email)))
    xml = ('<?xml version="1.0" encoding="utf-8"?>\n'
           '<Autodiscover xmlns="http://schemas.microsoft.com/exchange/autodiscover/responseschema/2006">\n'
           '  <Response xmlns="http://schemas.microsoft.com/exchange/autodiscover/outlook/responseschema/2006a">\n'
           '    <Account>\n      <AccountType>email</AccountType>\n      <Action>settings</Action>\n'
           + proto('IMAP', 993) + proto('POP3', 995) + proto('SMTP', 465)
           + '    </Account>\n  </Response>\n</Autodiscover>\n')
    return Response(xml, mimetype='application/xml')
