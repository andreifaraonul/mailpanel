"""MailPanel - administration panel: domains, mailboxes, aliases, DNS connection, queue, server."""
import json
import re
import sqlite3
import subprocess
from functools import wraps

from flask import Response, Blueprint, render_template, request, session, redirect, url_for, flash, abort

import autoreply as ar
import avatars
import dnscheck
from common import (get_db, cfg, hash_password, verify_password, rate_limited, record_fail, run_helper,
                    password_problem, normalize_domain, valid_local, EMAIL_RE, new_csrf, MAILBOX_STATUS, fmt_quota,
                    get_setting, set_setting)

bp = Blueprint('admin', __name__, url_prefix='/admin')

SERVICES = ['postfix', 'dovecot', 'opendkim', 'nginx', 'mailpanel-admin', 'mailpanel-webmail', 'fail2ban']


@bp.app_context_processor
def inject():
    return {'STATUS': MAILBOX_STATUS}


def admin_required(view):
    @wraps(view)
    def wrapper(*a, **kw):
        user = session.get('admin')
        if not user or not get_db().execute('SELECT 1 FROM admins WHERE username=?', (user,)).fetchone():
            session.pop('admin', None)
            return redirect(url_for('admin.login'))
        return view(*a, **kw)
    return wrapper


def get_domain(did):
    d = get_db().execute('SELECT * FROM domains WHERE id=?', (did,)).fetchone()
    if not d:
        abort(404, 'Domeniul nu există.')
    return d


def safe_back(default):
    back = request.form.get('back') or ''
    return back if back.startswith('/') and not back.startswith('//') else default


# ---------------- auth ----------------
@bp.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        if rate_limited('admin', limit=5):
            flash('Prea multe încercări eșuate. Încearcă din nou peste 15 minute.', 'error')
            return render_template('admin_login.html'), 429
        u = request.form.get('username', '').strip()
        p = request.form.get('password', '')
        row = get_db().execute('SELECT * FROM admins WHERE username=?', (u,)).fetchone()
        if verify_password(p, row['password'] if row else None):
            session.clear()
            session['admin'] = u
            session.permanent = True
            new_csrf()
            return redirect(url_for('admin.dashboard'))
        record_fail('admin')
        flash('Utilizator sau parolă greșită.', 'error')
    if session.get('admin'):
        return redirect(url_for('admin.dashboard'))
    return render_template('admin_login.html')


@bp.route('/logout', methods=['POST'])
def logout():
    session.clear()
    return redirect(url_for('admin.login'))


# ---------------- dashboard ----------------
def service_status():
    out = {}
    for s in SERVICES:
        try:
            r = subprocess.run(['systemctl', 'is-active', s], capture_output=True, text=True, timeout=5)
            out[s] = r.stdout.strip() or 'unknown'
        except Exception:
            out[s] = 'unknown'
    return out


@bp.route('/')
@admin_required
def dashboard():
    db = get_db()
    rows = db.execute('''
        SELECT d.*,
          (SELECT COUNT(*) FROM mailboxes m WHERE m.domain_id=d.id) AS mcount,
          (SELECT COUNT(*) FROM mailboxes m WHERE m.domain_id=d.id AND m.status!='active') AS mdisabled,
          (SELECT COUNT(*) FROM aliases a WHERE a.domain_id=d.id) AS acount
        FROM domains d ORDER BY d.name''').fetchall()
    domains = [dict(r, dns=dnscheck.load(r['dns_status'])) for r in rows]
    counts = {k: 0 for k in MAILBOX_STATUS}
    for r in db.execute('SELECT status, COUNT(*) n FROM mailboxes GROUP BY status'):
        counts[r['status']] = r['n']
    stats = {'domains': len(domains), 'mailboxes': sum(counts.values()), 'counts': counts,
             'aliases': db.execute('SELECT COUNT(*) FROM aliases').fetchone()[0]}
    return render_template('admin_dashboard.html', domains=domains, stats=stats,
                           services=service_status(), c=cfg())


# ---------------- domains ----------------
@bp.route('/domains/add', methods=['POST'])
@admin_required
def domain_add():
    name = normalize_domain(request.form.get('name'))
    if not name:
        flash('Nume de domeniu invalid. Exemplu corect: firma-mea.ro', 'error')
        return redirect(url_for('admin.dashboard'))
    if name == cfg().get('hostname'):
        flash('Adaugă domeniul principal (ex: firma.ro), nu hostname-ul serverului.', 'error')
        return redirect(url_for('admin.dashboard'))
    db = get_db()
    try:
        cur = db.execute('INSERT INTO domains (name, description) VALUES (?,?)',
                         (name, request.form.get('description', '').strip()[:200]))
        db.commit()
    except sqlite3.IntegrityError:
        flash('Domeniul %s există deja.' % name, 'error')
        return redirect(url_for('admin.dashboard'))
    ok, out = run_helper('dkim-add', name)
    if ok:
        flash('Domeniul %s a fost adăugat. Urmează pașii de conectare de mai jos.' % name, 'ok')
    else:
        flash('Domeniu adăugat, dar generarea DKIM a eșuat: %s' % out[-300:], 'error')
    return redirect(url_for('admin.domain', did=cur.lastrowid) + '#connect')


def dkim_value(domain):
    ok, out = run_helper('dkim-show', domain)
    if not ok:
        return None
    return ''.join(re.findall(r'"([^"]*)"', out)) or None


def quota_usage():
    ok, out = run_helper('quota-all', timeout=30)
    usage = {}
    if ok:
        for line in out.splitlines():
            parts = line.split('\t')
            if len(parts) >= 5 and parts[2] == 'STORAGE' and parts[3].isdigit():
                usage[parts[0].lower()] = int(parts[3]) * 1024
    return usage


def dns_records(domain, dkim):
    c = cfg()
    host, ip = c.get('hostname', ''), c.get('public_ip', '')
    return [
        {'key': 'mx', 'type': 'MX', 'name': domain, 'value': host, 'note': 'Prioritate 10 - unde ajung mailurile'},
        {'key': 'spf', 'type': 'TXT', 'name': domain, 'value': 'v=spf1 mx a:%s ip4:%s ~all' % (host, ip),
         'note': 'SPF - cine are voie să trimită'},
        {'key': 'dkim', 'type': 'TXT', 'name': 'mail._domainkey.' + domain,
         'value': dkim or '(cheia DKIM lipsește - regenerează)', 'note': 'DKIM - semnătura mailurilor'},
        {'key': 'dmarc', 'type': 'TXT', 'name': '_dmarc.' + domain,
         'value': 'v=DMARC1; p=quarantine; rua=mailto:postmaster@%s; fo=1' % domain, 'note': 'DMARC - politica'},
        {'key': 'a', 'type': 'A', 'name': host, 'value': ip,
         'note': 'Hostname-ul serverului - o singură dată, pentru toate domeniile'},
        {'key': 'ptr', 'type': 'PTR', 'name': ip, 'value': host,
         'note': 'Reverse DNS - se cere de la furnizorul de internet, nu din DNS-ul domeniului'},
    ]


def dns_records_extra(domain):
    """Optional records: email apps (Outlook, Thunderbird, phones) find the settings by themselves."""
    host = cfg().get('hostname', '')
    return [
        {'key': 'autoconfig', 'type': 'CNAME', 'name': 'autoconfig.' + domain, 'value': host,
         'note': 'Thunderbird, K-9, FairEmail - configurare automată'},
        {'key': 'autodiscover', 'type': 'CNAME', 'name': 'autodiscover.' + domain, 'value': host,
         'note': 'Outlook - configurare automată'},
        {'key': 'srv_autodiscover', 'type': 'SRV', 'name': '_autodiscover._tcp.' + domain,
         'value': '0 0 443 ' + host, 'note': 'Outlook - prioritate 0, pondere 0, port 443'},
        {'key': 'srv_imaps', 'type': 'SRV', 'name': '_imaps._tcp.' + domain, 'value': '0 1 993 ' + host,
         'note': 'IMAP (RFC 6186)'},
        {'key': 'srv_pop3s', 'type': 'SRV', 'name': '_pop3s._tcp.' + domain, 'value': '10 1 995 ' + host,
         'note': 'POP3'},
        {'key': 'srv_submissions', 'type': 'SRV', 'name': '_submissions._tcp.' + domain,
         'value': '0 1 465 ' + host, 'note': 'SMTP trimitere (RFC 8314)'},
        {'key': 'srv_submission', 'type': 'SRV', 'name': '_submission._tcp.' + domain,
         'value': '10 1 587 ' + host, 'note': 'SMTP trimitere STARTTLS'},
    ]


@bp.route('/domains/<int:did>')
@admin_required
def domain(did):
    d = get_domain(did)
    db = get_db()
    mailboxes = db.execute('SELECT * FROM mailboxes WHERE domain_id=? ORDER BY local_part', (did,)).fetchall()
    aliases = db.execute('SELECT * FROM aliases WHERE domain_id=? ORDER BY source', (did,)).fetchall()
    avs = avatars.versions(db, [r['email'] for r in mailboxes])
    return render_template('admin_domain.html', d=d, mailboxes=mailboxes, aliases=aliases, avs=avs,
                           records=dns_records(d['name'], dkim_value(d['name'])),
                           extra=dns_records_extra(d['name']),
                           dns=dnscheck.load(d['dns_status']), usage=quota_usage(), c=cfg())


@bp.route('/domains/<int:did>/check', methods=['POST'])
@admin_required
def domain_check(did):
    d = get_domain(did)
    c = cfg()
    try:
        res = dnscheck.check(d['name'], c.get('hostname', ''), c.get('public_ip', ''), dkim_value(d['name']))
    except Exception as e:
        flash('Verificarea DNS a eșuat: %s' % e, 'error')
        return redirect(url_for('admin.domain', did=did) + '#connect')
    db = get_db()
    db.execute('UPDATE domains SET dns_status=? WHERE id=?', (json.dumps(res), did))
    db.commit()
    if res['connected']:
        flash('Domeniul %s este conectat! (%d/%d verificări OK)' % (d['name'], res['score'], res['total']), 'ok')
    else:
        flash('DNS incomplet pentru %s (%d/%d). Vezi mai jos ce lipsește. Modificările DNS pot dura până la câteva ore.'
              % (d['name'], res['score'], res['total']), 'error')
    return redirect(url_for('admin.domain', did=did) + '#connect')


@bp.route('/domains/<int:did>/toggle', methods=['POST'])
@admin_required
def domain_toggle(did):
    d = get_domain(did)
    db = get_db()
    db.execute('UPDATE domains SET active=? WHERE id=?', (0 if d['active'] else 1, did))
    db.commit()
    if d['active']:
        for m in db.execute('SELECT email FROM mailboxes WHERE domain_id=?', (did,)).fetchall():
            run_helper('kick', m['email'])
    flash('Domeniul %s a fost %s.' % (d['name'], 'suspendat (nicio adresă de pe el nu mai funcționează)'
                                      if d['active'] else 'reactivat'), 'ok')
    return redirect(url_for('admin.domain', did=did))


@bp.route('/domains/<int:did>/edit', methods=['POST'])
@admin_required
def domain_edit(did):
    get_domain(did)
    db = get_db()
    db.execute('UPDATE domains SET description=? WHERE id=?', (request.form.get('description', '').strip()[:200], did))
    db.commit()
    flash('Descriere salvată.', 'ok')
    return redirect(url_for('admin.domain', did=did))


@bp.route('/domains/<int:did>/delete', methods=['POST'])
@admin_required
def domain_delete(did):
    d = get_domain(did)
    if request.form.get('confirm', '').strip().lower() != d['name']:
        flash('Pentru ștergere scrie exact numele domeniului.', 'error')
        return redirect(url_for('admin.domain', did=did))
    db = get_db()
    for m in db.execute('SELECT email FROM mailboxes WHERE domain_id=?', (did,)).fetchall():
        run_helper('kick', m['email'])
    db.execute('DELETE FROM aliases WHERE domain_id=?', (did,))
    db.execute('DELETE FROM avatars WHERE email IN (SELECT email FROM mailboxes WHERE domain_id=?)', (did,))
    db.execute('DELETE FROM mailboxes WHERE domain_id=?', (did,))
    db.execute('DELETE FROM domains WHERE id=?', (did,))
    db.commit()
    ok, out = run_helper('domain-del', d['name'])
    flash('Domeniul %s și toate mesajele lui au fost șterse.' % d['name'] if ok
          else 'Domeniu șters din baza de date, dar curățarea fișierelor a eșuat: ' + out[-200:],
          'ok' if ok else 'error')
    return redirect(url_for('admin.dashboard'))


@bp.route('/domains/<int:did>/dkim', methods=['POST'])
@admin_required
def domain_dkim(did):
    d = get_domain(did)
    ok, out = run_helper('dkim-regen', d['name'])
    flash('Cheie DKIM nouă generată. Actualizează înregistrarea DNS!' if ok else 'Eroare DKIM: ' + out[-300:],
          'ok' if ok else 'error')
    return redirect(url_for('admin.domain', did=did) + '#connect')


# ---------------- mailboxes ----------------
QUOTA_UNITS = {'MB': 1, 'GB': 1024, 'TB': 1024 * 1024}
QUOTA_MAX = 100 * 1024 * 1024  # 100 TB


def parse_quota(v, default=2048, unit=None):
    """Quota in MB from the form: value + unit (MB / GB / TB) or 'unlimited' (stored as 0)."""
    if unit == 'unlimited':
        return 0
    try:
        mb = int(round(float(str(v).replace(',', '.')) * QUOTA_UNITS.get(unit or 'MB', 1)))
    except (TypeError, ValueError):
        return default
    if mb <= 0:
        return 0 if unit is None else default  # legacy field: 0 = unlimited
    return min(mb, QUOTA_MAX)


def form_quota(form, default=2048):
    if form.get('quota_unit'):
        return parse_quota(form.get('quota_val'), default, form.get('quota_unit'))
    return parse_quota(form.get('quota_mb'), default)


def apply_status(rows, status):
    db = get_db()
    for m in rows:
        db.execute('UPDATE mailboxes SET status=? WHERE id=?', (status, m['id']))
    db.commit()
    if status != 'active':
        for m in rows:
            run_helper('kick', m['email'])  # close open IMAP / webmail sessions right away


def delete_mailboxes(rows):
    db = get_db()
    for m in rows:
        run_helper('kick', m['email'])
        db.execute('DELETE FROM avatars WHERE email=?', (m['email'],))
        db.execute('DELETE FROM mailboxes WHERE id=?', (m['id'],))
    db.commit()
    errors = []
    for m in rows:
        local, _, dom = m['email'].partition('@')
        ok, _out = run_helper('mailbox-del', dom, local)
        if not ok:
            errors.append(m['email'])
    return errors


@bp.route('/domains/<int:did>/mailboxes/add', methods=['POST'])
@admin_required
def mailbox_add(did):
    d = get_domain(did)
    local = request.form.get('local_part', '').strip().lower()
    pw = request.form.get('password', '')
    back = url_for('admin.domain', did=did) + '#mailboxes'
    if not valid_local(local):
        flash('Nume de utilizator invalid (litere mici, cifre, . _ - +).', 'error')
        return redirect(back)
    prob = password_problem(pw)
    if prob:
        flash(prob, 'error')
        return redirect(back)
    email = '%s@%s' % (local, d['name'])
    db = get_db()
    if db.execute('SELECT 1 FROM aliases WHERE source=?', (email,)).fetchone():
        flash('Există deja o redirecționare %s. Șterge-o întâi.' % email, 'error')
        return redirect(back)
    try:
        db.execute('INSERT INTO mailboxes (domain_id, local_part, email, password, name, quota_mb, status) '
                   'VALUES (?,?,?,?,?,?,?)',
                   (did, local, email, hash_password(pw), request.form.get('name', '').strip()[:100],
                    form_quota(request.form), 'active'))
        db.commit()
        flash('Adresa %s a fost creată cu succes.' % email, 'ok')
    except sqlite3.IntegrityError:
        flash('Adresa %s există deja.' % email, 'error')
    return redirect(back)


def get_mailbox(mid):
    m = get_db().execute('SELECT m.*, d.name AS domain FROM mailboxes m JOIN domains d ON d.id=m.domain_id '
                         'WHERE m.id=?', (mid,)).fetchone()
    if not m:
        abort(404, 'Adresa nu există.')
    return m


@bp.route('/mailboxes/<int:mid>', methods=['GET', 'POST'])
@admin_required
def mailbox_edit(mid):
    m = get_mailbox(mid)
    db = get_db()
    if request.method == 'POST' and request.form.get('op') in ('avatar', 'avatar_delete'):
        if request.form.get('op') == 'avatar':
            val, err = avatars.parse_upload(request.form.get('avatar', ''))
            if err:
                flash(err, 'error')
            else:
                avatars.save_own(db, m['email'], *val)
                flash('Poza de profil pentru %s a fost salvată.' % m['email'], 'ok')
        else:
            avatars.delete_own(db, m['email'])
            flash('Poza de profil pentru %s a fost ștearsă.' % m['email'], 'ok')
        return redirect(url_for('admin.mailbox_edit', mid=mid))
    if request.method == 'POST' and request.form.get('op') == 'autoreply':
        values, err = ar.parse(request.form, m['email'])
        if err:
            flash(err, 'error')
        else:
            ok, out = ar.save(db, mid, m['email'], values)
            flash('Răspunsul automat / redirecționarea pentru %s au fost salvate.' % m['email'] if ok
                  else 'Salvat, dar filtrul nu a putut fi activat: %s' % out, 'ok' if ok else 'error')
        return redirect(url_for('admin.mailbox_edit', mid=mid) + '#autoreply')
    if request.method == 'POST':
        pw = request.form.get('password', '')
        if pw:
            prob = password_problem(pw)
            if prob:
                flash(prob, 'error')
                return redirect(url_for('admin.mailbox_edit', mid=mid))
            db.execute('UPDATE mailboxes SET password=? WHERE id=?', (hash_password(pw), mid))
        db.execute('UPDATE mailboxes SET name=?, quota_mb=? WHERE id=?',
                   (request.form.get('name', '').strip()[:100],
                    form_quota(request.form, m['quota_mb']), mid))
        db.commit()
        status = request.form.get('status')
        if status in MAILBOX_STATUS and status != m['status']:
            apply_status([m], status)
        elif pw:
            run_helper('kick', m['email'])
        flash('Adresa %s a fost actualizată%s.' % (m['email'], ', iar parola a fost schimbată' if pw else ''), 'ok')
        return redirect(url_for('admin.domain', did=m['domain_id']) + '#mailboxes')
    return render_template('admin_mailbox.html', m=m, cfg_host=cfg().get('hostname', ''), st=ar.state(m),
                           avs=avatars.versions(db, [m['email']]))


@bp.route('/mailboxes/<int:mid>/avatar')
@admin_required
def mailbox_avatar(mid):
    m = get_mailbox(mid)
    own = avatars.get_own(get_db(), m['email'])
    if not own:
        return Response(status=404)
    resp = Response(own[1], mimetype=own[0])
    resp.headers['Cache-Control'] = 'private, max-age=2592000'
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    return resp


@bp.route('/mailboxes/<int:mid>/status', methods=['POST'])
@admin_required
def mailbox_status(mid):
    m = get_mailbox(mid)
    status = request.form.get('status')
    if status not in MAILBOX_STATUS:
        abort(400)
    apply_status([m], status)
    flash('%s este acum: %s' % (m['email'], MAILBOX_STATUS[status][0]), 'ok')
    return redirect(safe_back(url_for('admin.domain', did=m['domain_id']) + '#mailboxes'))


@bp.route('/mailboxes/<int:mid>/delete', methods=['POST'])
@admin_required
def mailbox_delete(mid):
    m = get_mailbox(mid)
    errors = delete_mailboxes([m])
    flash('Adresa %s și mesajele ei au fost șterse.' % m['email'] if not errors
          else 'Ștearsă din baza de date, dar fișierele nu au putut fi șterse.', 'ok' if not errors else 'error')
    return redirect(safe_back(url_for('admin.domain', did=m['domain_id']) + '#mailboxes'))


@bp.route('/mailboxes/bulk', methods=['POST'])
@admin_required
def mailbox_bulk():
    ids = [int(x) for x in request.form.getlist('ids') if x.isdigit()]
    op = request.form.get('op', '')
    back = safe_back(url_for('admin.mailboxes'))
    if not ids:
        flash('Nu ai selectat nicio adresă.', 'error')
        return redirect(back)
    rows = get_db().execute('SELECT * FROM mailboxes WHERE id IN (%s)' % ','.join('?' * len(ids)), ids).fetchall()
    if op in MAILBOX_STATUS:
        apply_status(rows, op)
        flash('%d adrese sunt acum: %s' % (len(rows), MAILBOX_STATUS[op][0]), 'ok')
    elif op == 'quota':
        mb = form_quota(request.form, -1)
        if mb < 0:
            flash('Valoare de spațiu invalidă.', 'error')
        else:
            db = get_db()
            db.executemany('UPDATE mailboxes SET quota_mb=? WHERE id=?', [(mb, r['id']) for r in rows])
            db.commit()
            flash('Spațiu setat la %s pentru %d adrese.' % (fmt_quota(mb), len(rows)), 'ok')
    elif op == 'delete':
        errors = delete_mailboxes(rows)
        flash('%d adrese șterse.' % len(rows) if not errors else 'Erori la: ' + ', '.join(errors),
              'ok' if not errors else 'error')
    return redirect(back)


@bp.route('/mailboxes')
@admin_required
def mailboxes():
    q = request.args.get('q', '').strip().lower()
    st = request.args.get('status', '')
    sql = 'SELECT m.*, d.name AS domain FROM mailboxes m JOIN domains d ON d.id=m.domain_id WHERE 1=1'
    args = []
    if q:
        sql += ' AND (m.email LIKE ? OR m.name LIKE ?)'
        args += ['%' + q + '%'] * 2
    if st in MAILBOX_STATUS:
        sql += ' AND m.status=?'
        args.append(st)
    rows = get_db().execute(sql + ' ORDER BY d.name, m.local_part', args).fetchall()
    return render_template('admin_mailboxes.html', rows=rows, q=q, st=st, usage=quota_usage(),
                           avs=avatars.versions(get_db(), [r['email'] for r in rows]))


# ---------------- auto-replies (all mailboxes) ----------------
@bp.route('/autoreplies', methods=['GET', 'POST'])
@admin_required
def autoreplies():
    db = get_db()
    mid = request.values.get('mid', type=int)
    m = get_mailbox(mid) if mid else None
    if request.method == 'POST':
        if not m:
            abort(400)
        op = request.form.get('op')
        if op == 'autoreply':
            values, err = ar.parse(request.form, m['email'])
            if err:
                flash(err, 'error')
                return redirect(url_for('admin.autoreplies', mid=m['id']) + '#autoreply')
            ok, out = ar.save(db, m['id'], m['email'], values)
            flash(('Setările pentru %s au fost salvate.' % m['email']) if ok
                  else 'Salvat, dar filtrul nu a putut fi activat: %s' % out, 'ok' if ok else 'error')
            return redirect(url_for('admin.autoreplies'))
        if op in ('stop_ar', 'stop_fwd'):
            col = 'ar_enabled=0' if op == 'stop_ar' else "fwd_to='', fwd_keep=1"
            db.execute('UPDATE mailboxes SET %s WHERE id=?' % col, (m['id'],))
            db.commit()
            ok, out = ar.sync(m['email'])
            flash(('%s pentru %s.' % ('Răspunsul automat a fost oprit' if op == 'stop_ar' else 'Redirecționarea a fost oprită',
                                         m['email'])) if ok else 'Eroare la actualizarea filtrului: %s' % out,
                  'ok' if ok else 'error')
            return redirect(url_for('admin.autoreplies'))
        abort(400)
    boxes = db.execute('SELECT m.*, d.name AS domain FROM mailboxes m JOIN domains d ON d.id=m.domain_id '
                       'ORDER BY d.name, m.local_part').fetchall()
    active = [{'m': b, 'st': ar.state(b), 'start': ar.fmt(b['ar_start']), 'end': ar.fmt(b['ar_end'])}
              for b in boxes if b['ar_enabled'] or b['fwd_to']]
    return render_template('admin_autoreplies.html', boxes=boxes, active=active, m=m,
                           st=ar.state(m) if m else None)

# ---------------- aliases ----------------
@bp.route('/domains/<int:did>/aliases/add', methods=['POST'])
@admin_required
def alias_add(did):
    d = get_domain(did)
    db = get_db()
    back = url_for('admin.domain', did=did) + '#aliases'
    src = request.form.get('source', '').strip().lower()
    if src in ('', '*', '@'):
        source = '@' + d['name']
    elif valid_local(src):
        source = '%s@%s' % (src, d['name'])
    else:
        flash('Adresă sursă invalidă.', 'error')
        return redirect(back)
    dests = [x.strip().lower() for x in re.split(r'[\s,;]+', request.form.get('destination', '')) if x.strip()]
    bad = [x for x in dests if not EMAIL_RE.match(x)]
    if not dests or bad:
        flash('Destinații invalide: %s' % (', '.join(bad) or 'niciuna'), 'error')
        return redirect(back)
    if db.execute('SELECT 1 FROM mailboxes WHERE email=?', (source,)).fetchone() and source not in dests:
        dests.insert(0, source)
    try:
        db.execute('INSERT INTO aliases (domain_id, source, destination, name) VALUES (?,?,?,?)',
                   (did, source, ', '.join(dict.fromkeys(dests)), clean_name(request.form.get('name', ''))))
        db.commit()
        flash('Redirecționarea %s a fost creată.' % ('catch-all ' + source if source.startswith('@') else source), 'ok')
    except sqlite3.IntegrityError:
        flash('Redirecționarea %s există deja.' % source, 'error')
    return redirect(back)


def clean_name(v):
    return ' '.join((v or '').replace('"', '').replace('<', '').replace('>', '').split())[:80]


@bp.route('/aliases/<int:aid>/name', methods=['POST'])
@admin_required
def alias_name(aid):
    db = get_db()
    a = db.execute('SELECT * FROM aliases WHERE id=?', (aid,)).fetchone() or abort(404)
    name = clean_name(request.form.get('name', ''))
    db.execute('UPDATE aliases SET name=? WHERE id=?', (name, aid))
    db.commit()
    flash(('Numele pentru %s este acum „%s”.' % (a['source'], name)) if name else 'Numele pentru %s a fost șters.' % a['source'], 'ok')
    return redirect(url_for('admin.domain', did=a['domain_id']) + '#aliases')


@bp.route('/aliases/<int:aid>/toggle', methods=['POST'])
@admin_required
def alias_toggle(aid):
    db = get_db()
    a = db.execute('SELECT * FROM aliases WHERE id=?', (aid,)).fetchone() or abort(404)
    db.execute('UPDATE aliases SET active=? WHERE id=?', (0 if a['active'] else 1, aid))
    db.commit()
    flash('Redirecționarea %s a fost %s.' % (a['source'], 'oprită' if a['active'] else 'pornită'), 'ok')
    return redirect(url_for('admin.domain', did=a['domain_id']) + '#aliases')


@bp.route('/aliases/<int:aid>/delete', methods=['POST'])
@admin_required
def alias_delete(aid):
    db = get_db()
    a = db.execute('SELECT * FROM aliases WHERE id=?', (aid,)).fetchone() or abort(404)
    db.execute('DELETE FROM aliases WHERE id=?', (aid,))
    db.commit()
    flash('Redirecționarea %s a fost ștearsă.' % a['source'], 'ok')
    return redirect(url_for('admin.domain', did=a['domain_id']) + '#aliases')


# ---------------- queue ----------------
@bp.route('/queue', methods=['GET', 'POST'])
@admin_required
def queue():
    if request.method == 'POST':
        op = request.form.get('op')
        if op == 'flush':
            subprocess.run(['postqueue', '-f'], capture_output=True, timeout=30)
            flash('Coada a fost re-procesată.', 'ok')
        elif op in ('delete', 'delete_all'):
            qid = 'ALL' if op == 'delete_all' else request.form.get('id', '')
            ok, out = run_helper('queue-del', qid)
            flash('Șters din coadă.' if ok else 'Eroare: ' + out[-200:], 'ok' if ok else 'error')
        return redirect(url_for('admin.queue'))
    items = []
    try:
        r = subprocess.run(['postqueue', '-j'], capture_output=True, text=True, timeout=20)
        for line in r.stdout.splitlines():
            try:
                items.append(json.loads(line))
            except ValueError:
                pass
    except Exception:
        flash('Nu pot citi coada Postfix.', 'error')
    return render_template('admin_queue.html', items=items)


# ---------------- server settings ----------------
@bp.route('/settings', methods=['GET', 'POST'])
@admin_required
def settings():
    if request.method == 'POST':
        op = request.form.get('op')
        if op == 'name':
            name = re.sub(r'[\x00-\x1f<>]', '', request.form.get('panel_name', '')).strip()[:40]
            set_setting('panel_name', name or 'MailPanel')
            flash('Numele panoului a fost salvat.', 'ok')
        elif op == 'hostname':
            host = normalize_domain(request.form.get('hostname'))
            if not host:
                flash('Hostname invalid.', 'error')
            else:
                ok, out = run_helper('set-hostname', host)
                flash('Hostname schimbat în %s.' % host if ok else 'Eroare: ' + out[-300:], 'ok' if ok else 'error')
        elif op == 'ip':
            ok, out = run_helper('set-ip', request.form.get('public_ip', '').strip())
            flash('IP public salvat.' if ok else 'IP invalid.', 'ok' if ok else 'error')
        elif op == 'update_check':
            ok, out = run_helper('update-check', timeout=60)
            flash(' · '.join(l.strip() for l in out.strip().splitlines() if l.strip()) or 'Verificare eșuată.',
                  'ok' if ok else 'error')
            return redirect(url_for('admin.settings') + '#updates')
        elif op == 'update_start':
            ok, out = run_helper('update-start', 'force' if request.form.get('force') else 'normal', timeout=30)
            flash('Actualizarea a pornit în fundal. Durează 1-3 minute; panoul se repornește singur la final.' if ok
                  else 'Nu am putut porni actualizarea: ' + out.strip()[-300:], 'ok' if ok else 'error')
            return redirect(url_for('admin.settings') + '#updates')
        elif op == 'auto_update':
            on = request.form.get('on') == '1'
            ok, out = run_helper('auto-update', 'on' if on else 'off')
            flash(('Actualizările automate sunt ' + ('pornite.' if on else 'oprite.')) if ok else 'Eroare: ' + out[-200:],
                  'ok' if ok else 'error')
            return redirect(url_for('admin.settings') + '#updates')
        elif op == 'ssl':
            names = [cfg().get('hostname', '')]
            for x in re.split(r'[\s,;]+', request.form.get('extra', '')):
                n = normalize_domain(x)
                if n and n not in names:
                    names.append(n)
            ok, out = run_helper('ssl', *names, timeout=240)
            flash(('Certificat Let\'s Encrypt instalat pentru: ' + ', '.join(names)) if ok
                  else 'Let\'s Encrypt a eșuat (verifică DNS-ul și portul 80): ' + out[-600:], 'ok' if ok else 'error')
        return redirect(url_for('admin.settings'))
    ok, cert = run_helper('cert-info')
    return render_template('admin_settings.html', c=cfg(), cert=cert if ok else 'necunoscut',
                           services=service_status(), pname=get_setting('panel_name', 'MailPanel'), upd=update_info())


def update_info():
    def load(p):
        try:
            with open(p) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}
    v = load('/etc/mailpanel/version.json')
    st = load('/var/lib/mailpanel/update-state.json')
    try:
        ver = open('/opt/mailpanel/VERSION').read().strip()
    except OSError:
        ver = '?'
    try:
        auto = subprocess.run(['systemctl', 'is-enabled', 'mailpanel-update.timer'], capture_output=True,
                              text=True, timeout=5).stdout.strip() == 'enabled'
    except Exception:
        auto = False
    ok, out = run_helper('update-status', timeout=15)
    lines = out.strip().splitlines() if ok else []
    return {'version': ver, 'commit': v.get('commit', ''), 'repo': v.get('repo', 'andreifaraonul/mailpanel'),
            'installed': v.get('installed'), 'auto': auto, 'state': st,
            'running': bool(lines) and lines[0] == 'running', 'log': '\n'.join(lines[1:])}


# ---------------- admins ----------------
@bp.route('/admins', methods=['GET', 'POST'])
@admin_required
def admins():
    db = get_db()
    if request.method == 'POST':
        op = request.form.get('op')
        if op == 'add':
            u = request.form.get('username', '').strip()
            pw = request.form.get('password', '')
            prob = password_problem(pw)
            if not re.match(r'^[A-Za-z0-9._@-]{3,64}$', u):
                flash('Nume de utilizator invalid.', 'error')
            elif prob:
                flash(prob, 'error')
            else:
                try:
                    db.execute('INSERT INTO admins (username, password) VALUES (?,?)', (u, hash_password(pw)))
                    db.commit()
                    flash('Administrator %s adăugat.' % u, 'ok')
                except sqlite3.IntegrityError:
                    flash('Utilizatorul există deja.', 'error')
        elif op == 'delete':
            u = request.form.get('username')
            if u == session.get('admin'):
                flash('Nu te poți șterge pe tine.', 'error')
            else:
                db.execute('DELETE FROM admins WHERE username=?', (u,))
                db.commit()
                flash('Administrator șters.', 'ok')
        elif op == 'passwd':
            row = db.execute('SELECT * FROM admins WHERE username=?', (session['admin'],)).fetchone()
            new = request.form.get('new', '')
            prob = password_problem(new)
            if not verify_password(request.form.get('current', ''), row['password']):
                flash('Parola curentă este greșită.', 'error')
            elif prob:
                flash(prob, 'error')
            elif new != request.form.get('confirm'):
                flash('Parolele nu coincid.', 'error')
            else:
                db.execute('UPDATE admins SET password=? WHERE id=?', (hash_password(new), row['id']))
                db.commit()
                flash('Parola a fost schimbată.', 'ok')
        elif op == 'rename':
            new_u = request.form.get('username', '').strip()
            if not re.match(r'^[A-Za-z0-9._@-]{3,64}$', new_u):
                flash('Nume de utilizator invalid.', 'error')
            else:
                try:
                    db.execute('UPDATE admins SET username=? WHERE username=?', (new_u, session['admin']))
                    db.commit()
                    session['admin'] = new_u
                    flash('Numele de utilizator a fost schimbat în %s.' % new_u, 'ok')
                except sqlite3.IntegrityError:
                    flash('Utilizatorul există deja.', 'error')
        return redirect(url_for('admin.admins'))
    rows = db.execute('SELECT username, created_at FROM admins ORDER BY username').fetchall()
    return render_template('admin_admins.html', rows=rows)
