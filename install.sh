#!/bin/bash
# MailPanel - install engine (non-interactive). Normally started by mailpanel-setup.sh.
# Supported: Ubuntu 22.04 / 24.04, Debian 12.
#
# Environment (all optional):
#   MP_HOST          mail server hostname      (ex: mail.firma.ro)
#   MP_WEBMAIL_HOST  hostname for webmail      (ex: webmail.firma.ro)
#   MP_ADMIN_HOST    hostname for admin panel  (ex: admin.firma.ro)
#   MP_PUBLIC_IP     public IPv4 of the server
#   MP_ADMIN_USER / MP_ADMIN_PASS   panel administrator to create / update
#   MP_SET_HOSTNAME=1               also set the system hostname to MP_HOST
#   MP_AUTO_UPDATE=1|0              daily automatic updates from GitHub (unset = keep current setting)
#   MP_REPO / MP_BRANCH / MP_COMMIT where this copy came from (written by setup.sh)
set -euo pipefail
cd "$(dirname "$0")"
SRC=$(pwd)
[ "$(id -u)" = 0 ] || { echo "Rulează ca root"; exit 1; }
export DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8

CONF=/etc/mailpanel/config.json
DB=/var/lib/mailpanel/mail.db
cfg_get() { [ -f "$CONF" ] && python3 -c "import json,sys;print(json.load(open('$CONF')).get(sys.argv[1],''))" "$1" 2>/dev/null || true; }

HOST=${MP_HOST:-$(cfg_get hostname)}
HOST=${HOST:-$(hostname -f 2>/dev/null || hostname)}
case "$HOST" in *.*) ;; *) HOST="mail.$HOST.local" ;; esac
WEBMAIL_HOST=${MP_WEBMAIL_HOST:-$(cfg_get webmail_host)}
ADMIN_HOST=${MP_ADMIN_HOST:-$(cfg_get admin_host)}
PUBIP=${MP_PUBLIC_IP:-$(cfg_get public_ip)}
[ -n "$PUBIP" ] || PUBIP=$(curl -s -4 --max-time 8 https://api.ipify.org || curl -s -4 --max-time 8 https://ifconfig.me || true)
LOCALIP=$(hostname -I | awk '{print $1}')

echo ">>> Pregătire sistem"
echo "postfix postfix/main_mailer_type select Internet Site" | debconf-set-selections
echo "postfix postfix/mailname string $HOST" | debconf-set-selections
if [ "${MP_SET_HOSTNAME:-0}" = 1 ]; then
  hostnamectl set-hostname "$HOST" 2>/dev/null || echo "$HOST" > /etc/hostname
  grep -q " $HOST" /etc/hosts || echo "127.0.1.1 $HOST ${HOST%%.*}" >> /etc/hosts
fi

echo ">>> Instalare pachete (poate dura câteva minute)"
apt-get update -qq
apt-get install -y -qq postfix postfix-sqlite dovecot-core dovecot-imapd dovecot-pop3d dovecot-lmtpd dovecot-sqlite \
  dovecot-sieve dovecot-managesieved postfix-policyd-spf-python python3-dkim python3-spf \
  opendkim opendkim-tools sqlite3 nginx python3 python3-flask python3-cryptography python3-dnspython \
  python3-systemd gunicorn certbot fail2ban rsyslog sudo openssl curl ca-certificates >/dev/null

echo ">>> Utilizatori și directoare"
getent group vmail >/dev/null || groupadd -g 5000 vmail
id vmail >/dev/null 2>&1 || useradd -u 5000 -g vmail -d /var/vmail -s /usr/sbin/nologin -M vmail
id mailpanel >/dev/null 2>&1 || useradd -r -U -d /opt/mailpanel -s /usr/sbin/nologin mailpanel
usermod -aG mailpanel postfix
mkdir -p /var/vmail /opt/mailpanel/bin /var/lib/mailpanel /etc/mailpanel/ssl /var/www/letsencrypt
chown vmail:vmail /var/vmail && chmod 770 /var/vmail

echo ">>> Copiere aplicație"
rm -rf /opt/mailpanel/app
cp -r "$SRC/app" /opt/mailpanel/app
find /opt/mailpanel/app -name __pycache__ -prune -exec rm -rf {} +
install -m 755 "$SRC/bin/mp-helper" "$SRC/bin/mailctl" "$SRC/bin/mailpanel-update" "$SRC/bin/mailpanel-uninstall" /opt/mailpanel/bin/
ln -sf /opt/mailpanel/bin/mailpanel-uninstall /usr/local/sbin/mailpanel-uninstall
install -m 644 "$SRC/VERSION" /opt/mailpanel/VERSION
ln -sf /opt/mailpanel/bin/mailpanel-update /usr/local/sbin/mailpanel-update
ln -sf /opt/mailpanel/bin/mailctl /usr/local/sbin/mailctl
chown -R root:root /opt/mailpanel
find /opt/mailpanel/app -type d -exec chmod 755 {} +; find /opt/mailpanel/app -type f -exec chmod 644 {} +

python3 - "$HOST" "${PUBIP:-}" "$LOCALIP" "$WEBMAIL_HOST" "$ADMIN_HOST" <<'PY'
import json, os, secrets, sys
from cryptography.fernet import Fernet
p = '/etc/mailpanel/config.json'
c = json.load(open(p)) if os.path.exists(p) else {}
c.setdefault('db', '/var/lib/mailpanel/mail.db')
c.setdefault('secret_key', secrets.token_hex(32))
c.setdefault('fernet_key', Fernet.generate_key().decode())
c.update(hostname=sys.argv[1], public_ip=sys.argv[2], local_ip=sys.argv[3],
         webmail_host=sys.argv[4], admin_host=sys.argv[5])
json.dump(c, open(p, 'w'), indent=2)
PY
chown root:mailpanel "$CONF"; chmod 640 "$CONF"

echo ">>> Bază de date"
/opt/mailpanel/bin/mailctl init-db >/dev/null
chown mailpanel:mailpanel /var/lib/mailpanel "$DB"; chmod 770 /var/lib/mailpanel; chmod 660 "$DB"

echo ">>> Certificat SSL inițial"
CURCN=$(openssl x509 -in /etc/mailpanel/ssl/fullchain.pem -noout -subject 2>/dev/null | sed 's/.*CN *= *//' || true)
if [ ! -L /etc/mailpanel/ssl/fullchain.pem ] && [ "$CURCN" != "$HOST" ]; then
  SAN="DNS:$HOST"; for h in $WEBMAIL_HOST $ADMIN_HOST; do SAN="$SAN,DNS:$h"; done
  openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj "/CN=$HOST" -addext "subjectAltName=$SAN" \
    -keyout /etc/mailpanel/ssl/privkey.pem -out /etc/mailpanel/ssl/fullchain.pem 2>/dev/null
  chmod 600 /etc/mailpanel/ssl/privkey.pem; chmod 644 /etc/mailpanel/ssl/fullchain.pem
fi
mkdir -p /etc/letsencrypt/renewal-hooks/deploy
printf '#!/bin/sh\nsystemctl reload postfix dovecot nginx\n' > /etc/letsencrypt/renewal-hooks/deploy/mailpanel.sh
chmod 755 /etc/letsencrypt/renewal-hooks/deploy/mailpanel.sh

echo ">>> Configurare Postfix (SMTP)"
mkdir -p /etc/postfix/sqlite
mkcf() { printf 'dbpath = %s\nquery = %s\n' "$DB" "$2" > "/etc/postfix/sqlite/$1.cf"; }
mkcf domains      "SELECT 1 FROM domains WHERE name='%s' AND active=1"
mkcf mailboxes    "SELECT 1 FROM mailboxes m JOIN domains d ON d.id=m.domain_id WHERE m.email='%s' AND m.status IN ('active','suspended') AND d.active=1"
mkcf aliases      "SELECT a.destination FROM aliases a JOIN domains d ON d.id=a.domain_id WHERE a.source='%s' AND a.active=1 AND d.active=1"
mkcf mailbox_self "SELECT m.email FROM mailboxes m JOIN domains d ON d.id=m.domain_id WHERE m.email='%s' AND m.status IN ('active','suspended') AND d.active=1"
mkcf sender_login "SELECT email FROM mailboxes WHERE email='%s' AND status='active' UNION SELECT destination FROM aliases WHERE source='%s' AND active=1"
chown -R root:postfix /etc/postfix/sqlite; chmod 750 /etc/postfix/sqlite; chmod 640 /etc/postfix/sqlite/*.cf

S=proxy:sqlite:/etc/postfix/sqlite
postconf -e \
  "myhostname=$HOST" 'myorigin=$myhostname' 'mydestination=localhost' \
  'mynetworks=127.0.0.0/8 [::1]/128' 'inet_interfaces=all' 'inet_protocols=ipv4' \
  'smtpd_banner=$myhostname ESMTP' 'biff=no' 'append_dot_mydomain=no' 'disable_vrfy_command=yes' \
  "virtual_mailbox_domains=$S/domains.cf" "virtual_mailbox_maps=$S/mailboxes.cf" \
  "virtual_alias_maps=$S/aliases.cf, $S/mailbox_self.cf" "smtpd_sender_login_maps=$S/sender_login.cf" \
  'virtual_transport=lmtp:unix:private/dovecot-lmtp' \
  'smtpd_tls_cert_file=/etc/mailpanel/ssl/fullchain.pem' 'smtpd_tls_key_file=/etc/mailpanel/ssl/privkey.pem' \
  'smtpd_tls_security_level=may' 'smtpd_tls_auth_only=yes' 'smtpd_tls_loglevel=1' \
  'smtpd_tls_mandatory_protocols=!SSLv2,!SSLv3,!TLSv1,!TLSv1.1' 'smtpd_tls_protocols=!SSLv2,!SSLv3,!TLSv1,!TLSv1.1' \
  'smtp_tls_security_level=may' 'smtp_tls_CApath=/etc/ssl/certs' 'smtp_tls_loglevel=1' \
  'smtpd_sasl_type=dovecot' 'smtpd_sasl_path=private/auth' 'smtpd_sasl_auth_enable=no' \
  'smtpd_helo_required=yes' \
  'smtpd_helo_restrictions=permit_mynetworks,permit_sasl_authenticated,reject_invalid_helo_hostname,reject_non_fqdn_helo_hostname' \
  'smtpd_sender_restrictions=permit_mynetworks,permit_sasl_authenticated,reject_non_fqdn_sender,reject_unknown_sender_domain' \
  'smtpd_relay_restrictions=permit_mynetworks,permit_sasl_authenticated,defer_unauth_destination' \
  'smtpd_recipient_restrictions=permit_mynetworks,permit_sasl_authenticated,reject_non_fqdn_recipient,reject_unknown_recipient_domain,reject_unauth_destination,check_policy_service unix:private/policyd-spf' \
  'policyd-spf_time_limit=3600' \
  'smtpd_data_restrictions=reject_unauth_pipelining' \
  'message_size_limit=52428800' 'mailbox_size_limit=0' 'recipient_delimiter=+' \
  'smtpd_milters=inet:127.0.0.1:8891' 'non_smtpd_milters=$smtpd_milters' 'milter_default_action=accept' 'milter_protocol=6' \
  'compatibility_level=3.6'
for svc in submission smtps; do
  postconf -M "$svc/inet=$svc inet n - y - - smtpd"
  postconf -P "$svc/inet/syslog_name=postfix/$svc" \
    "$svc/inet/smtpd_sasl_auth_enable=yes" "$svc/inet/smtpd_tls_auth_only=yes" \
    "$svc/inet/smtpd_client_restrictions=permit_sasl_authenticated,reject" \
    "$svc/inet/smtpd_sender_restrictions=reject_sender_login_mismatch,permit_sasl_authenticated,reject" \
    "$svc/inet/smtpd_recipient_restrictions=permit_sasl_authenticated,reject" \
    "$svc/inet/smtpd_relay_restrictions=permit_sasl_authenticated,reject" \
    "$svc/inet/milter_macro_daemon_name=ORIGINATING"
done
postconf -P "submission/inet/smtpd_tls_security_level=encrypt" "smtps/inet/smtpd_tls_wrappermode=yes"
# SPF check of incoming mail: only adds a Received-SPF header (shown in webmail), never rejects
SPFUSER=policyd-spf; id "$SPFUSER" >/dev/null 2>&1 || SPFUSER=nobody
postconf -M "policyd-spf/unix=policyd-spf unix - n n - 0 spawn user=$SPFUSER argv=/usr/bin/policyd-spf"
mkdir -p /etc/postfix-policyd-spf-python
cat > /etc/postfix-policyd-spf-python/policyd-spf.conf <<'EOF'
# MailPanel: mark only, do not reject (avoids losing mail from badly configured senders)
debugLevel = 1
TestOnly = 1
HELO_reject = False
Mail_From_reject = False
PermError_reject = False
TempError_Defer = False
Header_Type = SPF
skip_addresses = 127.0.0.0/8,::ffff:127.0.0.0/104,::1
EOF

echo ">>> Configurare Dovecot (IMAP, POP3, Sieve)"
sed -i 's/^!include auth-system.conf.ext/#!include auth-system.conf.ext/' /etc/dovecot/conf.d/10-auth.conf
cat > /etc/dovecot/dovecot-sql.conf.ext <<EOF
driver = sqlite
connect = $DB
default_pass_scheme = SHA512-CRYPT
password_query = SELECT m.email AS user, m.password FROM mailboxes m JOIN domains d ON d.id=m.domain_id WHERE m.email='%u' AND m.status='active' AND d.active=1
user_query = SELECT 5000 AS uid, 5000 AS gid, '/var/vmail/%d/%n' AS home, '*:storage=' || m.quota_mb || 'M' AS quota_rule FROM mailboxes m JOIN domains d ON d.id=m.domain_id WHERE m.email='%u' AND m.status IN ('active','suspended') AND d.active=1
iterate_query = SELECT email AS user FROM mailboxes
EOF
chmod 600 /etc/dovecot/dovecot-sql.conf.ext
cat > /etc/dovecot/conf.d/15-mailboxes.conf <<'EOF'
namespace inbox {
  inbox = yes
  mailbox Drafts {
    special_use = \Drafts
    auto = subscribe
  }
  mailbox Junk {
    special_use = \Junk
    auto = subscribe
  }
  mailbox Trash {
    special_use = \Trash
    auto = subscribe
  }
  mailbox Sent {
    special_use = \Sent
    auto = subscribe
  }
  mailbox "Sent Messages" {
    special_use = \Sent
  }
}
EOF
cat > /etc/dovecot/local.conf <<'EOF'
# MailPanel
protocols = imap pop3 lmtp sieve
listen = *
mail_location = maildir:/var/vmail/%d/%n/Maildir
mail_uid = vmail
mail_gid = vmail
first_valid_uid = 5000
last_valid_uid = 5000
mail_privileged_group = mail
mail_plugins = $mail_plugins quota
ssl = required
ssl_cert = </etc/mailpanel/ssl/fullchain.pem
ssl_key = </etc/mailpanel/ssl/privkey.pem
ssl_min_protocol = TLSv1.2
ssl_prefer_server_ciphers = yes
disable_plaintext_auth = yes
auth_mechanisms = plain login
auth_username_format = %Lu
recipient_delimiter = +
lmtp_save_to_detail_mailbox = no
passdb {
  driver = sql
  args = /etc/dovecot/dovecot-sql.conf.ext
}
userdb {
  driver = sql
  args = /etc/dovecot/dovecot-sql.conf.ext
}
service lmtp {
  unix_listener /var/spool/postfix/private/dovecot-lmtp {
    mode = 0600
    user = postfix
    group = postfix
  }
}
service auth {
  unix_listener /var/spool/postfix/private/auth {
    mode = 0660
    user = postfix
    group = postfix
  }
  unix_listener auth-userdb {
    mode = 0600
    user = vmail
  }
}
service imap-login {
  inet_listener imap {
    port = 143
  }
  inet_listener imaps {
    port = 993
    ssl = yes
  }
}
service pop3-login {
  inet_listener pop3 {
    port = 110
  }
  inet_listener pop3s {
    port = 995
    ssl = yes
  }
}
service managesieve-login {
  inet_listener sieve {
    port = 4190
  }
}
protocol imap {
  mail_plugins = $mail_plugins imap_quota
  mail_max_userip_connections = 30
}
protocol pop3 {
  mail_max_userip_connections = 10
  pop3_uidl_format = %08Xu%08Xv
}
protocol lmtp {
  mail_plugins = $mail_plugins sieve
  postmaster_address = postmaster@%d
}
plugin {
  quota = maildir:User quota
  quota_exceeded_message = Casuta de mail a destinatarului este plina.
  # auto-reply / forwarding (written by MailPanel, also editable through ManageSieve)
  sieve = file:~/sieve;active=~/.dovecot.sieve
  sieve_max_redirects = 5
  sieve_redirect_envelope_from = recipient
  sieve_vacation_use_original_recipient = yes
  sieve_vacation_min_period = 1d
  sieve_vacation_max_period = 30d
}
EOF

printf 'hostname = %s\n' "$HOST" >> /etc/dovecot/local.conf

echo ">>> Configurare DKIM"
mkdir -p /etc/opendkim/keys
touch /etc/opendkim/KeyTable /etc/opendkim/SigningTable
printf '127.0.0.1\nlocalhost\n::1\n' > /etc/opendkim/TrustedHosts
chown -R opendkim:opendkim /etc/opendkim/keys; chmod 750 /etc/opendkim/keys
cat > /etc/opendkim.conf <<'EOF'
Syslog                  yes
SyslogSuccess           yes
UMask                   007
UserID                  opendkim
PidFile                 /run/opendkim/opendkim.pid
Mode                    sv
Socket                  inet:8891@127.0.0.1
Canonicalization        relaxed/simple
SignatureAlgorithm      rsa-sha256
OversignHeaders         From
KeyTable                /etc/opendkim/KeyTable
SigningTable            refile:/etc/opendkim/SigningTable
ExternalIgnoreList      /etc/opendkim/TrustedHosts
InternalHosts           /etc/opendkim/TrustedHosts
EOF
# results of incoming signature checks go into an Authentication-Results header with our name;
# forged headers claiming our name are removed
printf 'AuthservID              %s\nAlwaysAddARHeader       yes\nRemoveARFrom            %s\n' "$HOST" "$HOST" >> /etc/opendkim.conf
if [ -f /etc/default/opendkim ]; then
  sed -i 's|^SOCKET=.*|SOCKET=inet:8891@127.0.0.1|' /etc/default/opendkim
  grep -q '^SOCKET=' /etc/default/opendkim || echo 'SOCKET=inet:8891@127.0.0.1' >> /etc/default/opendkim
  if [ -x /lib/opendkim/opendkim.service.generate ]; then /lib/opendkim/opendkim.service.generate; systemctl daemon-reload; fi
fi
echo 'mailpanel ALL=(root) NOPASSWD: /opt/mailpanel/bin/mp-helper' > /etc/sudoers.d/mailpanel
chmod 440 /etc/sudoers.d/mailpanel; visudo -cf /etc/sudoers.d/mailpanel >/dev/null

echo ">>> Servicii web (webmail + panou admin)"
if [ -f /etc/systemd/system/mailpanel.service ]; then
  systemctl disable --now mailpanel.service 2>/dev/null || true; rm -f /etc/systemd/system/mailpanel.service
fi
mkunit() {
  cat > "/etc/systemd/system/$1.service" <<EOF
[Unit]
Description=$5
After=network.target dovecot.service postfix.service

[Service]
User=mailpanel
Group=mailpanel
WorkingDirectory=/opt/mailpanel/app
Environment=PYTHONDONTWRITEBYTECODE=1 MAILPANEL_ROLE=$2
ExecStart=/usr/bin/gunicorn --workers $4 --threads 4 --timeout 300 --bind 127.0.0.1:$3 --access-logfile - app:app
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
}
mkunit mailpanel-webmail webmail 8000 3 "MailPanel Webmail"
mkunit mailpanel-admin admin 8001 2 "MailPanel - panou de administrare"

proxy_block() {  # port
  cat <<EOF
    ssl_certificate     /etc/mailpanel/ssl/fullchain.pem;
    ssl_certificate_key /etc/mailpanel/ssl/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_session_cache shared:MP:10m;
    server_tokens off;
    location /static/ { alias /opt/mailpanel/app/static/; expires 7d; }
    location / {
        proxy_pass http://127.0.0.1:$1;
        proxy_set_header Host \$host;
        proxy_set_header X-Forwarded-For \$remote_addr;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header X-Forwarded-Host \$http_host;
        proxy_read_timeout 300;
    }
EOF
}
{
  echo "# generat de MailPanel - nu edita manual, rulează din nou installerul"
  echo "server {"
  echo "    listen 80 default_server;"
  echo "    server_name _;"
  echo "    location /.well-known/acme-challenge/ { root /var/www/letsencrypt; }"
  echo "    # Thunderbird & co. ask for the settings over plain http first"
  for p in "= /mail/config-v1.1.xml" "= /.well-known/autoconfig/mail/config-v1.1.xml"; do
    echo "    location $p { proxy_pass http://127.0.0.1:8000; proxy_set_header Host \$host; proxy_set_header X-Forwarded-For \$remote_addr; }"
  done
  echo "    location / { return 301 https://\$host\$request_uri; }"
  echo "}"
  echo "# webmail (implicit pe 443)"
  echo "server {"
  echo "    listen 443 ssl http2 default_server;"
  echo "    server_name _;"
  echo "    client_max_body_size 60m;"
  proxy_block 8000
  echo "}"
  if [ -n "$ADMIN_HOST" ]; then
    echo "# panou admin pe domeniul lui"
    echo "server {"
    echo "    listen 443 ssl http2;"
    echo "    server_name $ADMIN_HOST;"
    echo "    client_max_body_size 5m;"
    proxy_block 8001
    echo "}"
  fi
  echo "# panou admin pe portul 8443 (acces și prin IP)"
  echo "server {"
  echo "    listen 8443 ssl http2;"
  echo "    server_name _;"
  echo "    client_max_body_size 5m;"
  echo "    error_page 497 https://\$host:8443\$request_uri;"
  proxy_block 8001
  echo "}"
} > /etc/nginx/sites-available/mailpanel
ln -sf /etc/nginx/sites-available/mailpanel /etc/nginx/sites-enabled/mailpanel
rm -f /etc/nginx/sites-enabled/default
nginx -t 2>/dev/null

echo ">>> Protecție anti brute-force (fail2ban)"
cat > /etc/fail2ban/jail.d/mailpanel.local <<'EOF'
[DEFAULT]
bantime = 1h
findtime = 10m
maxretry = 6
ignoreip = 127.0.0.1/8 ::1 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16

[sshd]
enabled = true

[postfix]
enabled = true
mode = aggressive
port = smtp,465,submission

[dovecot]
enabled = true
port = imap,imaps,pop3,pop3s,4190

[mailpanel]
enabled = true
backend = systemd
port = http,https,8443
maxretry = 5
EOF
cat > /etc/fail2ban/filter.d/mailpanel.conf <<'EOF'
[Definition]
failregex = MAILPANEL-AUTH-FAIL kind=\S+ ip=<HOST>$
journalmatch = _SYSTEMD_UNIT=mailpanel-admin.service + _SYSTEMD_UNIT=mailpanel-webmail.service
EOF

echo ">>> Pornire servicii"
systemctl daemon-reload
systemctl enable -q rsyslog postfix dovecot opendkim nginx mailpanel-webmail mailpanel-admin fail2ban
systemctl restart rsyslog opendkim dovecot postfix
systemctl restart mailpanel-webmail mailpanel-admin nginx fail2ban
for d in $(sqlite3 "$DB" "SELECT name FROM domains"); do /opt/mailpanel/bin/mp-helper dkim-add "$d" >/dev/null || true; done
for e in $(sqlite3 "$DB" "SELECT email FROM mailboxes WHERE ar_enabled=1 OR fwd_to<>''"); do
  /opt/mailpanel/bin/mp-helper sieve-sync "$e" >/dev/null || true
done

echo ">>> Cont administrator"
if [ -n "${MP_ADMIN_USER:-}" ] && [ -n "${MP_ADMIN_PASS:-}" ]; then
  /opt/mailpanel/bin/mailctl admin-add "$MP_ADMIN_USER" "$MP_ADMIN_PASS" >/dev/null 2>&1 \
    || /opt/mailpanel/bin/mailctl admin-passwd "$MP_ADMIN_USER" "$MP_ADMIN_PASS" >/dev/null
elif [ "$(sqlite3 "$DB" 'SELECT COUNT(*) FROM admins')" = "0" ]; then
  PW=$(python3 -c "import secrets;print(secrets.token_urlsafe(12))")
  /opt/mailpanel/bin/mailctl admin-add admin "$PW" >/dev/null
  echo "$PW" > /root/mailpanel-admin-password.txt; chmod 600 /root/mailpanel-admin-password.txt
  echo "ADMIN_GENERATED admin $PW"
fi
echo ">>> Actualizări automate"
FIRST_VJ=0; [ -f /etc/mailpanel/version.json ] || FIRST_VJ=1
python3 - "${MP_REPO:-}" "${MP_BRANCH:-}" "${MP_COMMIT:-}" "$(cat /opt/mailpanel/VERSION)" <<'PY'
import json, os, sys, time
p = '/etc/mailpanel/version.json'
old = json.load(open(p)) if os.path.exists(p) else {}
repo, branch, commit, ver = sys.argv[1:5]
json.dump({'version': ver, 'commit': commit,
           'repo': repo or old.get('repo') or 'andreifaraonul/mailpanel',
           'branch': branch or old.get('branch') or 'main',
           'installed': int(time.time())}, open(p, 'w'), indent=2)
PY
chmod 644 /etc/mailpanel/version.json
cat > /etc/systemd/system/mailpanel-update.service <<'EOF'
[Unit]
Description=MailPanel - actualizare automată de pe GitHub
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
ExecStart=/opt/mailpanel/bin/mailpanel-update --auto
TimeoutStartSec=1800
EOF
cat > /etc/systemd/system/mailpanel-update.timer <<'EOF'
[Unit]
Description=MailPanel - verificare zilnică de actualizări

[Timer]
OnCalendar=*-*-* 04:00:00
RandomizedDelaySec=2h
Persistent=true

[Install]
WantedBy=timers.target
EOF
systemctl daemon-reload
case "${MP_AUTO_UPDATE:-}" in
  1) systemctl enable -q --now mailpanel-update.timer ;;
  0) systemctl disable -q --now mailpanel-update.timer 2>/dev/null || true ;;
  *) [ $FIRST_VJ = 1 ] && systemctl enable -q --now mailpanel-update.timer ;;
esac
echo "AUTO_UPDATE $(systemctl is-enabled mailpanel-update.timer 2>/dev/null || echo disabled)"

echo ">>> Gata"
