"""Live DNS verification for a mail domain."""
import json
import re
import time

import dns.resolver
import dns.reversename


def _resolver():
    r = dns.resolver.Resolver(configure=False)
    r.nameservers = ['1.1.1.1', '8.8.8.8', '9.9.9.9']
    r.timeout = 2
    r.lifetime = 5
    return r


def _txt(r, name):
    try:
        return [b''.join(x.strings).decode(errors='replace') for x in r.resolve(name, 'TXT')]
    except Exception:
        return []


def _pkey(v):
    m = re.search(r'p=([A-Za-z0-9+/=\s]+)', v or '')
    return re.sub(r'\s', '', m.group(1)) if m else ''


def check(domain, host, ip, dkim_value):
    r = _resolver()
    res = {}
    try:
        mx = sorted((x.preference, str(x.exchange).rstrip('.').lower()) for x in r.resolve(domain, 'MX'))
    except Exception:
        mx = []
    res['mx'] = {'ok': any(h == host for _, h in mx), 'found': ', '.join('%d %s' % m for m in mx) or 'nicio înregistrare'}

    try:
        a = [x.address for x in r.resolve(host, 'A')]
    except Exception:
        a = []
    res['a'] = {'ok': ip in a, 'found': ', '.join(a) or 'nicio înregistrare'}

    spf = [t for t in _txt(r, domain) if t.lower().startswith('v=spf1')]
    spf_ok = len(spf) == 1 and any(k in spf[0] for k in ('ip4:' + ip, 'a:' + host, ' mx'))
    res['spf'] = {'ok': spf_ok, 'found': ' | '.join(spf) or 'nicio înregistrare',
                  'warn': 'Ai mai multe înregistrări SPF - trebuie una singură.' if len(spf) > 1 else ''}

    dk = [t for t in _txt(r, 'mail._domainkey.' + domain) if 'p=' in t]
    want = _pkey(dkim_value)
    res['dkim'] = {'ok': bool(want) and any(_pkey(t) == want for t in dk),
                   'found': (dk[0][:60] + '…') if dk else 'nicio înregistrare',
                   'warn': 'Cheia din DNS nu corespunde cu cea a serverului.' if dk and want and not any(_pkey(t) == want for t in dk) else ''}

    dm = [t for t in _txt(r, '_dmarc.' + domain) if t.upper().startswith('V=DMARC1')]
    res['dmarc'] = {'ok': bool(dm), 'found': dm[0] if dm else 'nicio înregistrare'}

    try:
        ptr = [str(x).rstrip('.').lower() for x in r.resolve(dns.reversename.from_address(ip), 'PTR')]
    except Exception:
        ptr = []
    res['ptr'] = {'ok': host in ptr, 'found': ', '.join(ptr) or 'nesetat'}

    required = ('mx', 'a', 'spf', 'dkim')
    return {'checked': int(time.time()), 'results': res,
            'connected': all(res[k]['ok'] for k in required),
            'score': sum(1 for v in res.values() if v['ok']), 'total': len(res)}


def load(raw):
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None
