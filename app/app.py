"""MailPanel - multi-domain mail server.

Two separate processes share this code:
  MAILPANEL_ROLE=admin    -> administration panel (own port, own session cookie)
  MAILPANEL_ROLE=webmail  -> webmail for users
"""
import os
from datetime import datetime, timedelta

from flask import Flask, render_template, request
from markupsafe import Markup
from werkzeug.middleware.proxy_fix import ProxyFix

from common import CONFIG, cfg, close_db, check_csrf, csrf_token, csrf_field, fmt_size, get_setting, fmt_quota, quota_parts

ROLE = os.environ.get('MAILPANEL_ROLE', 'webmail')

app = Flask(__name__)
app.secret_key = CONFIG['secret_key'] + ROLE
app.config.update(
    SESSION_COOKIE_NAME='mp_admin' if ROLE == 'admin' else 'mp_webmail',
    SESSION_COOKIE_SECURE=True,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Strict' if ROLE == 'admin' else 'Lax',
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8 if ROLE == 'admin' else 12),
    MAX_CONTENT_LENGTH=60 * 1024 * 1024,
)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

app.teardown_appcontext(close_db)
app.before_request(check_csrf)
app.jinja_env.filters['size'] = fmt_size
app.jinja_env.filters['quota'] = fmt_quota
app.jinja_env.globals['quota_parts'] = quota_parts
app.jinja_env.filters['datetime'] = lambda ts: datetime.fromtimestamp(int(ts)).strftime('%d.%m.%Y %H:%M') if ts else ''


ASSET_V = '16'


def webmail_url():
    host = cfg().get('webmail_host') or request.host.split(':')[0]
    return 'https://%s/' % host


def icon(name, cls=''):
    return Markup('<svg class="i %s" aria-hidden="true"><use href="/static/icons.svg?v=%s#%s"></use></svg>'
                  % (cls, ASSET_V, name))


def panel_name():
    try:
        return get_setting('panel_name', 'MailPanel') or 'MailPanel'
    except Exception:
        return 'MailPanel'


app.jinja_env.globals.update(csrf_token=csrf_token, csrf_field=csrf_field, webmail_url=webmail_url,
                             panel_name=panel_name, ROLE=ROLE, icon=icon,
                             ASSET_V=ASSET_V)

if ROLE == 'admin':
    import admin
    app.register_blueprint(admin.bp, url_prefix='')
else:
    import webmail
    app.register_blueprint(webmail.bp)


@app.after_request
def security_headers(resp):
    resp.headers.setdefault(
        'Content-Security-Policy',
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; frame-src 'self'; frame-ancestors 'self'; form-action 'self'; base-uri 'self'")
    resp.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    resp.headers['Referrer-Policy'] = 'same-origin'
    if ROLE == 'admin':
        resp.headers['Cache-Control'] = 'no-store'
    return resp


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(413)
@app.errorhandler(500)
def error_page(e):
    code = getattr(e, 'code', 500) or 500
    msg = getattr(e, 'description', '') if code != 500 else 'Eroare internă de server.'
    if code == 413:
        msg = 'Fișierele sunt prea mari (maxim 50 MB per mesaj).'
    if code == 404:
        msg = 'Pagina nu există.'
    return render_template('error.html', code=code, msg=msg), code
