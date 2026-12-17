"""MailPanel - HTML for composed mail: whitelist sanitizer, HTML -> text, inline images."""
import base64
import html
import re
from html.parser import HTMLParser

ALLOWED = {
    'a', 'b', 'strong', 'i', 'em', 'u', 's', 'strike', 'del', 'ins', 'p', 'br', 'div', 'span', 'font', 'blockquote',
    'ul', 'ol', 'li', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'pre', 'code', 'img', 'table', 'thead', 'tbody', 'tfoot',
    'tr', 'td', 'th', 'hr', 'sub', 'sup', 'small', 'big', 'center', 'mark', 'caption', 'col', 'colgroup',
}
VOID = {'br', 'img', 'hr', 'col'}
DROP_WITH_CONTENT = {'script', 'style', 'head', 'title', 'iframe', 'object', 'embed', 'svg', 'math', 'noscript',
                     'template', 'textarea', 'select', 'button', 'form', 'frameset', 'frame', 'applet', 'audio', 'video'}
ATTRS = {'href', 'src', 'alt', 'title', 'style', 'color', 'size', 'face', 'align', 'valign', 'dir', 'width', 'height',
         'colspan', 'rowspan', 'border', 'cellpadding', 'cellspacing', 'bgcolor', 'class', 'target', 'start', 'type'}
BAD_CSS = re.compile(r'expression|javascript:|vbscript:|behavior|-moz-binding|@import|url\s*\(\s*["\']?\s*(?!data:image/|https?:|cid:)',
                     re.I)


def _safe_url(v, img=False):
    v = (v or '').strip()
    low = re.sub(r'[\s\x00-\x1f]', '', v).lower()
    if img:
        return v if low.startswith(('data:image/png', 'data:image/jpeg', 'data:image/gif', 'data:image/webp',
                                    'cid:', 'https:', 'http:')) else None
    return v if low.startswith(('http:', 'https:', 'mailto:', '#')) else None


class _Sanitizer(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = []
        self.skip = 0
        self.stack = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in DROP_WITH_CONTENT:
            if tag not in VOID:
                self.skip += 1
            return
        if self.skip or tag not in ALLOWED:
            return
        parts = []
        for k, v in attrs:
            k = (k or '').lower()
            if k not in ATTRS or v is None:
                continue
            if k == 'href':
                v = _safe_url(v)
            elif k == 'src':
                v = _safe_url(v, img=True) if tag == 'img' else None
            elif k == 'style':
                v = None if BAD_CSS.search(v) else v.replace('\\', '')
            elif k == 'target':
                v = '_blank'
            if v is None:
                continue
            parts.append(' %s="%s"' % (k, html.escape(v, quote=True)))
        if tag == 'img' and not any(x.startswith(' src=') for x in parts):
            return  # image without a safe source: drop it
        if tag == 'a':
            parts.append(' rel="noopener noreferrer"')
        self.out.append('<%s%s>' % (tag, ''.join(parts)))
        if tag not in VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        if tag.lower() in DROP_WITH_CONTENT:
            return  # <iframe/> etc.: nothing to keep, and no end tag will come
        self.handle_starttag(tag, attrs)
        if tag.lower() not in VOID and tag.lower() in ALLOWED and not self.skip and self.stack and self.stack[-1] == tag.lower():
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in DROP_WITH_CONTENT:
            if self.skip:
                self.skip -= 1
            return
        if self.skip or tag not in ALLOWED or tag in VOID or tag not in self.stack:
            return
        while self.stack:
            t = self.stack.pop()
            self.out.append('</%s>' % t)
            if t == tag:
                break

    def handle_data(self, data):
        if not self.skip:
            self.out.append(html.escape(data, quote=False))

    def result(self):
        while self.stack:
            self.out.append('</%s>' % self.stack.pop())
        return ''.join(self.out)


def sanitize(markup):
    """Whitelist-clean HTML (no scripts, handlers, forms, frames or dangerous URLs)."""
    p = _Sanitizer()
    try:
        p.feed(markup or '')
        p.close()
    except Exception:
        return html.escape(markup or '')
    return p.result()


def body_of(markup):
    """Inner part of <body> for a full HTML document (or the markup itself)."""
    m = re.search(r'(?is)<body[^>]*>(.*)</body>', markup or '')
    return m.group(1) if m else (markup or '')


def text_to_html(text):
    return html.escape(text or '').replace('\r\n', '\n').replace('\n', '<br>')


def to_text(markup):
    """Readable plain-text alternative of composed HTML."""
    h = re.sub(r'(?is)<(script|style|head)[^>]*>.*?</\1>', '', markup or '')
    h = re.sub(r'(?is)<a\s[^>]*href="(https?://[^"]+)"[^>]*>(.*?)</a>',
               lambda m: m.group(2) if re.sub('<[^>]+>', '', m.group(2)).strip() == m.group(1)
               else '%s (%s)' % (m.group(2), m.group(1)), h)
    h = re.sub(r'(?i)<br\s*/?>', '\n', h)
    h = re.sub(r'(?i)<li[^>]*>', '\n• ', h)
    h = re.sub(r'(?i)<img[^>]*alt="([^"]*)"[^>]*>', r'[\1]', h)
    h = re.sub(r'(?i)<img[^>]*>', '[imagine]', h)
    h = re.sub(r'(?i)<hr[^>]*>', '\n----------\n', h)
    h = re.sub(r'(?i)</?(p|div|tr|h\d|ul|ol|table|pre|blockquote|center)(\s[^>]*)?>', '\n', h)
    h = re.sub(r'(?i)</t[dh]>', '\t', h)
    h = re.sub(r'<[^>]+>', '', h)
    h = html.unescape(h).replace('\xa0', ' ')
    h = re.sub(r'[ \t]+\n', '\n', h)
    h = re.sub(r'(?m)^--$', '-- ', h)  # keep the standard signature separator
    return re.sub(r'\n{3,}', '\n\n', h).strip() + '\n'


DATA_IMG = re.compile(r'src="data:image/(png|jpeg|gif|webp);base64,([A-Za-z0-9+/=\s]+)"')


def extract_images(markup, make_cid, max_total=20 * 1024 * 1024):
    """Turn data: images into cid: references. Returns (markup, [(cid, subtype, bytes)])."""
    found, total = [], [0]

    def repl(m):
        try:
            data = base64.b64decode(re.sub(r'\s', '', m.group(2)))
        except Exception:
            return 'src=""'
        total[0] += len(data)
        if total[0] > max_total:
            return 'src=""'
        cid = make_cid()
        found.append((cid, m.group(1), data))
        return 'src="cid:%s"' % cid
    return DATA_IMG.sub(repl, markup or ''), found


WRAP = ('<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
        '</head><body><div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;line-height:1.55;color:#202124">'
        '%s</div></body></html>')
