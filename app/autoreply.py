"""MailPanel - auto-reply / forwarding settings shared by webmail and the admin panel."""
import re
from datetime import date

from common import EMAIL_RE, run_helper

DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def state(m):
    """Human summary for a mailbox row: dict(on, label, cls)."""
    if not m['ar_enabled']:
        return {'on': False, 'label': 'Oprit', 'cls': 'plain'}
    today = date.today().isoformat()
    if m['ar_end'] and m['ar_end'] < today:
        return {'on': False, 'label': 'Expirat (%s)' % fmt(m['ar_end']), 'cls': 'warn'}
    if m['ar_start'] and m['ar_start'] > today:
        return {'on': True, 'label': 'Programat din %s' % fmt(m['ar_start']), 'cls': 'info'}
    return {'on': True, 'label': 'Activ' + (' până pe %s' % fmt(m['ar_end']) if m['ar_end'] else ''), 'cls': 'ok'}


def fmt(d):
    return '%s.%s.%s' % (d[8:10], d[5:7], d[:4]) if d and DATE_RE.match(d) else d


def parse(form, email):
    """Validate the form. Returns (values, error)."""
    v = {
        'ar_enabled': 1 if form.get('ar_enabled') else 0,
        'ar_name': ' '.join(re.sub(r'["\\<>\r\n]', '', form.get('ar_name', '')).split())[:80],
        'ar_subject': form.get('ar_subject', '').strip()[:200],
        'ar_body': form.get('ar_body', '').replace('\r\n', '\n').strip()[:5000],
        'ar_start': form.get('ar_start', '').strip(),
        'ar_end': form.get('ar_end', '').strip(),
        'fwd_keep': 0 if form.get('fwd_mode') == 'move' else 1,
    }
    try:
        v['ar_days'] = min(max(int(form.get('ar_days', 1)), 1), 30)
    except ValueError:
        v['ar_days'] = 1
    for k in ('ar_start', 'ar_end'):
        if v[k] and not DATE_RE.match(v[k]):
            return v, 'Dată invalidă.'
    if v['ar_start'] and v['ar_end'] and v['ar_end'] < v['ar_start']:
        return v, 'Data de sfârșit este înaintea celei de început.'
    if v['ar_enabled'] and not v['ar_body']:
        return v, 'Scrie mesajul răspunsului automat.'
    fwd = []
    for a in re.split(r'[\s,;]+', form.get('fwd_to', '').strip().lower()):
        if not a:
            continue
        if not EMAIL_RE.match(a) or not re.match(r'^[a-z0-9._+-]+@[a-z0-9.-]+\.[a-z]{2,}$', a):
            return v, 'Adresă de redirecționare invalidă: %s' % a
        if a == email:
            return v, 'Nu poți redirecționa mailurile către aceeași adresă.'
        if a not in fwd:
            fwd.append(a)
    if len(fwd) > 5:
        return v, 'Poți redirecționa către cel mult 5 adrese.'
    v['fwd_to'] = ' '.join(fwd)
    return v, None


def save(db, mailbox_id, email, values):
    """Store the settings and rebuild the Sieve script. Returns (ok, message)."""
    db.execute('UPDATE mailboxes SET ar_enabled=?, ar_name=?, ar_subject=?, ar_body=?, ar_start=?, ar_end=?, '
               'ar_days=?, fwd_to=?, fwd_keep=? WHERE id=?',
               (values['ar_enabled'], values['ar_name'], values['ar_subject'], values['ar_body'], values['ar_start'],
                values['ar_end'], values['ar_days'], values['fwd_to'], values['fwd_keep'], mailbox_id))
    db.commit()
    return sync(email)


def sync(email):
    ok, out = run_helper('sieve-sync', email)
    return ok, out.strip().splitlines()[-1] if out.strip() else ''
