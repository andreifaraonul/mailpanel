"""MailPanel - builds the per-mailbox Sieve script (auto-reply + forwarding).

Run as root by mp-helper:   python3 -I /opt/mailpanel/app/sievegen.py user@domain
It reads the settings from the database and writes ~/sieve/mailpanel.sieve for the
mailbox (Dovecot Pigeonhole, same storage ManageSieve uses), then activates it.
No Flask import here: this file must run standalone.
"""
import json
import os
import pwd
import re
import sqlite3
import subprocess
import sys

VMAIL = '/var/vmail'
SCRIPT = 'mailpanel'
EMAIL_RE = re.compile(r'^[a-z0-9._+-]+@[a-z0-9.-]+$')
DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def q(s):
    """Sieve quoted string (RFC 5228: only backslash and double quote need escaping)."""
    s = (s or '').replace('\r\n', '\n').replace('\r', '\n')
    return '"' + s.replace('\\', '\\\\').replace('"', '\\"') + '"'


def qlist(items):
    return '[' + ', '.join(q(i) for i in items) + ']'


def render(m, aliases=()):
    """m: mapping with email, name and the ar_* / fwd_* columns. Returns script text or None."""
    email = m['email']
    forwards = [a for a in (m['fwd_to'] or '').split() if EMAIL_RE.match(a) and a != email][:5]
    vacation = bool(m['ar_enabled']) and (m['ar_body'] or '').strip()
    if not vacation and not forwards:
        return None
    req = set()
    body = []
    if vacation:
        req.add('vacation')
        custom = m['ar_name'] if 'ar_name' in m.keys() else ''
        name = re.sub(r'["\\<>\r\n]', '', custom or m['name'] or '').strip()
        frm = '"%s" <%s>' % (name, email) if name else email
        days = min(max(int(m['ar_days'] or 1), 1), 30)
        args = [':days %d' % days]
        if (m['ar_subject'] or '').strip():
            args.append(':subject ' + q(m['ar_subject'].strip()[:200]))
        args.append(':from ' + q(frm))
        args.append(':addresses ' + qlist([email] + [a for a in aliases if a != email]))
        stmt = 'vacation %s\n    %s;' % (' '.join(args), q(m['ar_body'].strip()))
        conds = []
        if DATE_RE.match(m['ar_start'] or ''):
            conds.append('currentdate :value "ge" "date" %s' % q(m['ar_start']))
        if DATE_RE.match(m['ar_end'] or ''):
            conds.append('currentdate :value "le" "date" %s' % q(m['ar_end']))
        if conds:
            req.update(('date', 'relational'))
            body.append('if allof (%s) {\n  %s\n}' % (', '.join(conds), stmt))
        else:
            body.append(stmt)
    if forwards:
        keep = bool(m['fwd_keep'])
        if keep:
            req.add('copy')
        for a in forwards:
            body.append('redirect %s%s;' % (':copy ' if keep else '', q(a)))
    head = ('# MailPanel - generat automat din webmail / panoul admin.\n'
            '# Modificările făcute manual aici se pierd la următoarea salvare.\n')
    return head + 'require %s;\n\n' % qlist(sorted(req)) + '\n\n'.join(body) + '\n'


def sync(email, db_path):
    con = sqlite3.connect(db_path, timeout=15)
    con.row_factory = sqlite3.Row
    m = con.execute('SELECT * FROM mailboxes WHERE email=?', (email,)).fetchone()
    if not m:
        raise SystemExit('adresa nu există')
    aliases = [r[0] for r in con.execute(
        "SELECT source FROM aliases WHERE active=1 AND source NOT LIKE '@%' AND "
        "(',' || REPLACE(destination, ' ', '') || ',') LIKE ?", ('%,' + email + ',%',))]
    con.close()
    local, domain = email.split('@', 1)
    vm = pwd.getpwnam('vmail')
    home = os.path.join(VMAIL, domain, local)
    sdir = os.path.join(home, 'sieve')
    for d in (os.path.join(VMAIL, domain), home, sdir):
        if not os.path.isdir(d):
            os.mkdir(d, 0o700)
            os.chown(d, vm.pw_uid, vm.pw_gid)
    path = os.path.join(sdir, SCRIPT + '.sieve')
    link = os.path.join(home, '.dovecot.sieve')
    target = os.path.join('sieve', SCRIPT + '.sieve')
    text = render(m, aliases)
    for stale in (os.path.join(sdir, SCRIPT + '.svbin'), os.path.join(home, '.dovecot.svbin')):
        if os.path.exists(stale):
            os.remove(stale)
    if text is None:
        if os.path.islink(link) and os.readlink(link) == target:
            os.remove(link)
        return 'inactive'
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(text)
    os.chown(tmp, vm.pw_uid, vm.pw_gid)
    os.chmod(tmp, 0o600)
    p = subprocess.run(['sievec', tmp, os.path.join(sdir, '.check.svbin')], capture_output=True, text=True)
    if os.path.exists(os.path.join(sdir, '.check.svbin')):
        os.remove(os.path.join(sdir, '.check.svbin'))
    if p.returncode != 0:
        os.remove(tmp)
        raise SystemExit('script Sieve invalid: ' + (p.stderr or p.stdout).strip()[:300])
    os.replace(tmp, path)
    if os.path.islink(link) or os.path.exists(link):
        if not (os.path.islink(link) and os.readlink(link) == target):
            if not os.path.islink(link):  # keep a hand-written script instead of losing it
                os.replace(link, os.path.join(sdir, 'vechi-%d.sieve' % int(os.stat(link).st_mtime)))
            else:
                os.remove(link)
    if not os.path.islink(link):
        os.symlink(target, link)
        os.lchown(link, vm.pw_uid, vm.pw_gid)
    return 'active'


if __name__ == '__main__':
    if len(sys.argv) != 2 or not EMAIL_RE.match(sys.argv[1]):
        raise SystemExit('utilizare: sievegen.py user@domeniu')
    with open('/etc/mailpanel/config.json') as f:
        db = json.load(f).get('db', '/var/lib/mailpanel/mail.db')
    print(sync(sys.argv[1], db))
