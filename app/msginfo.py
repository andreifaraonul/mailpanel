"""MailPanel - where a message came from and whether it is authentic.

Reads the headers our own server added on delivery (topmost Received from Postfix,
Received-SPF from policyd-spf, Authentication-Results from OpenDKIM). Headers further
down were written by other servers and are only shown, never trusted. For older mail
without our stamps, DKIM/SPF are verified live when the libraries are available.
"""
import ipaddress
import re
import time
from email.utils import getaddresses, parsedate_to_datetime

try:
    import dns.resolver
except Exception:  # pragma: no cover
    dns = None
try:
    import dkim as dkimlib
except Exception:
    dkimlib = None
try:
    import spf as spflib
except Exception:
    spflib = None

_CACHE = {}
SECOND_LEVEL = {'co', 'com', 'org', 'net', 'gov', 'edu', 'ac', 'nom', 'ltd', 'plc', 'firm', 'info', 'store',
                'tm', 'rec', 'arts', 'ne', 'or', 'go'}


def _hdrs(msg, name):
    try:
        return [str(v) for v in (msg.get_all(name) or [])]
    except Exception:
        return []


def _addr(value):
    try:
        pairs = [(n, a) for n, a in getaddresses([value or '']) if a]
    except Exception:
        pairs = []
    return pairs[0] if pairs else ('', '')


def _domain(addr):
    return addr.rsplit('@', 1)[1].lower().strip('>. ') if addr and '@' in addr else ''


def org_domain(d):
    """Organizational domain (good enough without the full public suffix list)."""
    parts = (d or '').lower().strip('.').split('.')
    if len(parts) >= 3 and parts[-2] in SECOND_LEVEL and len(parts[-1]) == 2:
        return '.'.join(parts[-3:])
    return '.'.join(parts[-2:])


def _unfold(v):
    return re.sub(r'\s+', ' ', v or '').strip()


# ---------- Received chain ----------
REC_FROM = re.compile(r'^from\s+(\S+)(?:\s+\(([^)]*)\))?', re.I)
REC_BY = re.compile(r'\bby\s+([^\s;()]+)', re.I)
REC_WITH = re.compile(r'\bwith\s+(?!cipher\b)([A-Z0-9-]+)', re.I)
REC_TLS = re.compile(r'\(using\s+(TLS[^\s]*|SSLv?[^\s]*)\s+with cipher\s+([^\s)]+)', re.I)
IP_RE = re.compile(r'\[(?:IPv6:)?([0-9a-fA-F:.]+)\]')


def parse_received(value):
    v = _unfold(value)
    head, _, date = v.rpartition(';')
    if not head:
        head, date = v, ''
    hop = {'raw': v, 'from': '', 'rdns': '', 'ip': '', 'by': '', 'with': '', 'tls': '', 'date': None}
    m = REC_FROM.search(head)
    if m:
        hop['from'] = m.group(1).strip('[]')
        inner = m.group(2) or ''
        ipm = IP_RE.search(inner) or IP_RE.search(m.group(1))
        if ipm:
            hop['ip'] = ipm.group(1)
        rd = inner.split('[')[0].strip()
        if rd and rd.lower() != 'unknown' and not rd.lower().startswith(('helo=', 'ehlo=')):
            hop['rdns'] = rd.split()[0]
    m = REC_BY.search(head)
    if m:
        hop['by'] = m.group(1)
    m = REC_WITH.search(head)
    if m:
        hop['with'] = m.group(1).upper()
    m = REC_TLS.search(head)
    if m:
        hop['tls'] = '%s (%s)' % (m.group(1), m.group(2))
    elif hop['with'] in ('ESMTPS', 'ESMTPSA', 'LMTPS', 'SMTPS'):
        hop['tls'] = 'TLS'
    try:
        hop['date'] = parsedate_to_datetime(date.strip()) if date.strip() else None
    except Exception:
        hop['date'] = None
    return hop


def _loopback(ip):
    try:
        return ipaddress.ip_address(ip).is_loopback
    except ValueError:
        return False


def _public(ip):
    try:
        a = ipaddress.ip_address(ip)
        return not (a.is_private or a.is_loopback or a.is_link_local)
    except ValueError:
        return False


# ---------- trusted authentication headers ----------
def _ar_results(values, host):
    """Parse the first Authentication-Results header written by our server."""
    for v in values:
        v = _unfold(v)
        for _ in range(3):
            v = re.sub(r'\([^()]*\)', '', v)
        authserv = v.split(';', 1)[0].strip().split()[0].lower() if v else ''
        if authserv != host.lower():
            continue
        out = {}
        for part in v.split(';')[1:]:
            m = re.match(r'\s*(dkim|spf|dmarc)\s*=\s*(\w+)(.*)', part, re.I)
            if not m:
                continue
            kind, res, rest = m.group(1).lower(), m.group(2).lower(), m.group(3)
            props = dict((k.lower(), val) for k, val in re.findall(r'([\w.]+)=([^\s;]+)', rest))
            out.setdefault(kind, []).append({'result': res, 'props': props, 'comment': rest.strip()})
        return out
    return None


def _spf_header(values):
    """Topmost Received-SPF (added by our policyd-spf)."""
    if not values:
        return None
    v = _unfold(values[0])
    m = re.match(r'(\w+)', v)
    props = dict((k.lower(), val.strip('<>')) for k, val in re.findall(r'([\w-]+)=([^\s;]+)', v))
    return {'result': m.group(1).lower() if m else 'none', 'props': props}


def _dmarc_policy(domain):
    key = ('dmarc', domain)
    hit = _CACHE.get(key)
    if hit and hit[0] > time.time():
        return hit[1]
    rec = None
    if dns is not None:
        r = dns.resolver.Resolver()
        r.lifetime = 3
        for d in dict.fromkeys((domain, org_domain(domain))):
            try:
                txt = [b''.join(x.strings).decode(errors='replace') for x in r.resolve('_dmarc.' + d, 'TXT')]
            except Exception:
                txt = []
            txt = [t for t in txt if t.upper().startswith('V=DMARC1')]
            if txt:
                tags = dict((k.strip().lower(), v.strip()) for k, _, v in
                            (p.partition('=') for p in txt[0].split(';') if '=' in p))
                rec = {'p': tags.get('p', 'none').lower(), 'sp': tags.get('sp', '').lower(),
                       'adkim': tags.get('adkim', 'r').lower(), 'aspf': tags.get('aspf', 'r').lower(),
                       'org': d != domain, 'raw': txt[0]}
                break
    _CACHE[key] = (time.time() + 600, rec)
    if len(_CACHE) > 2000:
        _CACHE.clear()
    return rec


def _aligned(a, b, mode):
    if not a or not b:
        return False
    return a == b if mode == 's' else org_domain(a) == org_domain(b)


# ---------- quick check for the message list (no network) ----------
def trusted(msg, host):
    """True when the From address is proven: sent by an authenticated account of this server
    (envelope sender = From), or DKIM / SPF verified by our server and aligned with the From domain.
    Used to decide whether a sender's picture may be shown."""
    host = (host or '').lower()
    from_addr = _addr(str(msg.get('From', '')))[1].lower()
    from_dom = _domain(from_addr)
    if not from_dom:
        return False
    names = [k.lower() for k in msg.keys()]
    values = [str(v) for v in msg.values()]
    rec_pos = [i for i, n in enumerate(names) if n == 'received']
    if not rec_pos:
        return True  # stored directly by the account owner (Sent, Drafts, imported)
    entry, entry_pos = None, -1
    for k, pos in enumerate(rec_pos):
        hop = parse_received(values[pos])
        if hop['with'] in ('LMTP', 'LMTPS') or (hop['by'].lower() == host and not hop['from']):
            continue
        if hop['by'].lower() == host and hop['from']:
            entry, entry_pos = hop, pos
        break
    if entry is None:
        return False
    rp = _addr(str(msg.get('Return-Path', '')))[1].lower()
    if entry['with'] == 'ESMTPSA' or _loopback(entry['ip']):
        return bool(rp) and rp == from_addr
    above = lambda name: [v for i, (n, v) in enumerate(zip(names, values)) if n == name and i < entry_pos]
    ar = _ar_results(above('authentication-results'), host)
    if ar:
        for item in ar.get('dkim', []):
            d = (item['props'].get('header.d') or item['props'].get('header.i', '').lstrip('@').split('@')[-1]).lower()
            if item['result'] == 'pass' and d and org_domain(d) == org_domain(from_dom):
                return True
    spf = _spf_header(above('received-spf'))
    if spf and spf['result'] == 'pass':
        d = _domain(spf['props'].get('envelope-from', ''))
        if d and org_domain(d) == org_domain(from_dom):
            return True
    return False


# ---------- main ----------
def analyze(msg, raw, host):
    """Returns a dict for the template (see wm_details.html)."""
    host = (host or '').lower()
    from_name, from_addr = _addr(str(msg.get('From', '')))
    from_dom = _domain(from_addr)
    rp = _addr(str(msg.get('Return-Path', '')))[1]
    reply_to = _addr(str(msg.get('Reply-To', '')))[1]
    sender_hdr = _addr(str(msg.get('Sender', '')))[1]

    names = [k.lower() for k in msg.keys()]
    values = [str(v) for v in msg.values()]
    hops = [parse_received(v) for v in _hdrs(msg, 'Received')]
    # our own delivery hop: topmost Received written "by <our host>" with a "from" (not the LMTP hop)
    entry = None
    entry_pos = -1
    rec_pos = [i for i, n in enumerate(names) if n == 'received']
    for k, hop in enumerate(hops):
        if hop['with'] in ('LMTP', 'LMTPS') or (hop['by'].lower() == host and not hop['from']):
            continue  # local delivery hops (Dovecot LMTP, Postfix pickup)
        if hop['by'].lower() == host and hop['from']:
            entry = hop
            entry_pos = rec_pos[k] if k < len(rec_pos) else -1
            break
        if hop['by'].lower() != host:
            break

    def ours(name):
        """Headers added by our server while receiving (above our entry Received line)."""
        return [v for i, (n, v) in enumerate(zip(names, values)) if n == name and i < entry_pos]
    local = bool(entry and (entry['with'] == 'ESMTPSA' or _loopback(entry['ip'])))
    authenticated = bool(entry and entry['with'] == 'ESMTPSA')
    if entry is None and not hops:
        local = True  # saved directly through IMAP (Sent, Drafts) or created locally

    res = {
        'from_name': from_name, 'from_addr': from_addr, 'from_domain': from_dom,
        'return_path': rp, 'reply_to': reply_to, 'sender': sender_hdr,
        'reply_mismatch': bool(reply_to and _domain(reply_to) and org_domain(_domain(reply_to)) != org_domain(from_dom)),
        'message_id': _unfold(str(msg.get('Message-ID', ''))),
        'mailer': _unfold(str(msg.get('X-Mailer', '') or msg.get('User-Agent', ''))),
        'list': bool(msg.get('List-Id') or msg.get('List-Unsubscribe')),
        'list_unsub': _unfold(str(msg.get('List-Unsubscribe', ''))),
        'entry': entry, 'local': local, 'authenticated': authenticated,
        'hops': list(reversed(hops)), 'live': False,
        'spf': None, 'dkim': [], 'dmarc': None,
    }

    # SPF
    spf = _spf_header(ours('received-spf')) if entry and not local else None
    if spf:
        res['spf'] = {'result': spf['result'], 'domain': _domain(spf['props'].get('envelope-from', '')) or
                      spf['props'].get('helo', ''), 'ip': spf['props'].get('client-ip', '')}
    elif entry and not local and spflib is not None and entry['ip']:
        try:
            r, _expl = spflib.check2(i=entry['ip'], s=rp or 'postmaster@' + (entry['from'] or 'unknown'),
                                     h=entry['from'] or 'unknown', timeout=4)
            res['spf'] = {'result': r.lower(), 'domain': _domain(rp) or entry['from'], 'ip': entry['ip']}
            res['live'] = True
        except Exception:
            pass

    # DKIM: signatures present + verification
    sigs = []
    for v in _hdrs(msg, 'DKIM-Signature'):
        tags = dict((k.strip().lower(), re.sub(r'\s', '', val)) for k, _, val in
                    (p.partition('=') for p in _unfold(v).split(';') if '=' in p))
        sigs.append({'d': tags.get('d', '').lower(), 's': tags.get('s', ''), 'a': tags.get('a', ''),
                     'result': None})
    ar = _ar_results(ours('authentication-results'), host) if host and entry else None
    if ar and ar.get('dkim'):
        for item in ar['dkim']:
            d = (item['props'].get('header.d') or item['props'].get('header.i', '').lstrip('@')).lower()
            match = next((s for s in sigs if s['d'] == d and s['result'] is None), None)
            if match:
                match['result'] = item['result']
            elif d:
                sigs.append({'d': d, 's': item['props'].get('header.s', ''), 'a': item['props'].get('header.a', ''),
                             'result': item['result']})
    pending = [s for s in sigs if s['result'] is None]
    if pending and dkimlib is not None and raw:
        try:
            ok = bool(dkimlib.verify(raw))
        except Exception:
            ok = False
        # dkim.verify checks the first signature only; good enough for the fallback
        pending[0]['result'] = 'pass' if ok else 'fail'
        for s in pending[1:]:
            s['result'] = 'neverificat'
        res['live'] = True
    for s in sigs:
        if s['result'] is None:
            s['result'] = 'neverificat'
    res['dkim'] = sigs

    # DMARC (computed): aligned SPF or aligned DKIM pass
    if from_dom and not local:
        pol = _dmarc_policy(from_dom)
        spf_ok = bool(res['spf'] and res['spf']['result'] == 'pass' and
                      _aligned(res['spf']['domain'], from_dom, (pol or {}).get('aspf', 'r')))
        dkim_ok = any(s['result'] == 'pass' and _aligned(s['d'], from_dom, (pol or {}).get('adkim', 'r')) for s in sigs)
        if pol is None:
            res['dmarc'] = {'result': 'none', 'policy': '', 'aligned_spf': spf_ok, 'aligned_dkim': dkim_ok}
        else:
            p = pol['sp'] if pol['org'] and pol['sp'] else pol['p']
            res['dmarc'] = {'result': 'pass' if (spf_ok or dkim_ok) else 'fail', 'policy': p,
                            'aligned_spf': spf_ok, 'aligned_dkim': dkim_ok}

    # verdict for the badge
    dm = res['dmarc']
    aligned_dkim = any(s['result'] == 'pass' and from_dom and org_domain(s['d']) == org_domain(from_dom) for s in sigs)
    if local:
        res['verdict'] = ('ok', 'Trimis de pe acest server' + (' (cont autentificat)' if authenticated else ''))
    elif dm and dm['result'] == 'pass':
        res['verdict'] = ('ok', 'Expeditor verificat: %s' % from_dom)
    elif aligned_dkim:
        res['verdict'] = ('ok', 'Semnat DKIM de %s' % from_dom)
    elif (dm and dm['result'] == 'fail') or (res['spf'] and res['spf']['result'] == 'fail'
                                             and not any(s['result'] == 'pass' for s in sigs)):
        res['verdict'] = ('bad', 'Atenție: expeditorul NU a putut fi verificat - poate fi fals')
    elif any(s['result'] == 'pass' for s in sigs) or (res['spf'] and res['spf']['result'] == 'pass'):
        res['verdict'] = ('warn', 'Verificat parțial (semnătura nu aparține domeniului %s)' % (from_dom or '?'))
    else:
        res['verdict'] = ('none', 'Expeditor neverificat (mesaj fără semnătură)')

    # transit time from the first hop to us
    dated = [h['date'] for h in res['hops'] if h['date']]
    if len(dated) >= 2:
        try:
            res['transit'] = max(0, int((dated[-1] - dated[0]).total_seconds()))
        except Exception:
            res['transit'] = None
    else:
        res['transit'] = None
    return res
