#!/usr/bin/env bash
# =====================================================================
#  MailPanel - server de mail multi-domeniu cu webmail și panou admin
#  Sisteme suportate: Ubuntu 22.04 / 24.04, Debian 12 (VPS curat)
#
#  Instalare direct de pe GitHub:
#    curl -fsSL https://raw.githubusercontent.com/andreifaraonul/mailpanel/main/setup.sh | sudo bash
#  Fără întrebări:
#    curl -fsSL .../setup.sh | sudo MP_DOMAIN=firma.ro MP_ADMIN_PASS=... bash -s -- --yes
# =====================================================================
# The whole script lives in main(), so bash reads it completely before running anything
# (safe for "curl | bash").
set -uo pipefail
export LC_ALL=C.UTF-8 LANG=C.UTF-8 DEBIAN_FRONTEND=noninteractive
VERSION="2.4"
MP_REPO=${MP_REPO:-andreifaraonul/mailpanel}
MP_BRANCH=${MP_BRANCH:-main}

YES=0; UPDATE=0; UNINSTALL=0; UNARGS=()
for a in "$@"; do
  case "$a" in
    -y|--yes) YES=1; UNARGS+=(--yes) ;;
    -u|--update) UPDATE=1; YES=1 ;;
    --uninstall|--remove) UNINSTALL=1 ;;
    --dry-run|--no-backup|--keep-web) UNARGS+=("$a") ;;
    -h|--help) echo "Utilizare: sudo bash setup.sh [--yes | --update | --uninstall [--dry-run] [--no-backup] [--keep-web]]"
               echo "Vezi README pe github.com/$MP_REPO"; exit 0 ;;
  esac
done

# ---------- look & feel ----------
if [ -t 1 ]; then
  B=$'\e[1m'; D=$'\e[2m'; R=$'\e[38;5;203m'; G=$'\e[38;5;114m'; Y=$'\e[38;5;221m'
  C=$'\e[38;5;117m'; P=$'\e[38;5;141m'; W=$'\e[97m'; N=$'\e[0m'
else
  B=""; D=""; R=""; G=""; Y=""; C=""; P=""; W=""; N=""
fi
OK="${G}✔${N}"; FAIL="${R}✘${N}"; WARN="${Y}!${N}"; ARROW="${P}›${N}"

banner() {
  clear 2>/dev/null || true
  printf '%s' "$P"
  cat <<'ART'

   ███╗   ███╗ █████╗ ██╗██╗     ██████╗  █████╗ ███╗   ██╗███████╗██╗
   ████╗ ████║██╔══██╗██║██║     ██╔══██╗██╔══██╗████╗  ██║██╔════╝██║
   ██╔████╔██║███████║██║██║     ██████╔╝███████║██╔██╗ ██║█████╗  ██║
   ██║╚██╔╝██║██╔══██║██║██║     ██╔═══╝ ██╔══██║██║╚██╗██║██╔══╝  ██║
   ██║ ╚═╝ ██║██║  ██║██║███████╗██║     ██║  ██║██║ ╚████║███████╗███████╗
   ╚═╝     ╚═╝╚═╝  ╚═╝╚═╝╚══════╝╚═╝     ╚═╝  ╚═╝╚═╝  ╚═══╝╚══════╝╚══════╝
ART
  printf '%s' "$N"
  printf "   ${D}Server de mail multi-domeniu · Webmail · Panou de administrare · v%s${N}\n\n" "$VERSION"
}
hr()      { printf "${D}  ──────────────────────────────────────────────────────────────────────${N}\n"; }
section() { printf "\n  ${P}${B}%s${N}  ${B}${W}%s${N}\n" "$1" "$2"; hr; }
info()    { printf "  ${C}i${N}  %s\n" "$*"; }
good()    { printf "  ${OK}  %s\n" "$*"; }
warn()    { printf "  ${WARN}  ${Y}%s${N}\n" "$*"; }
bad()     { printf "  ${FAIL}  ${R}%s${N}\n" "$*"; }
die()     { printf "\n  ${FAIL}  ${R}${B}%s${N}\n\n" "$*"; exit 1; }

# ---------- input helpers (work when the script is piped, too) ----------
if [ "$YES" = 0 ] && [ -r /dev/tty ] && { : < /dev/tty; } 2>/dev/null; then INPUT=/dev/tty; else INPUT=/dev/stdin; fi
read_in() { IFS= read -r "$@" < "$INPUT" || true; }

ask() {  # ask "Întrebare" "implicit" VAR [validator]
  local q=$1 def=$2 var=$3 val=${4:-} v
  while true; do
    if [ "$YES" = 1 ]; then v=$def; else
      if [ -n "$def" ]; then printf "  ${ARROW} ${B}%s${N} ${D}[%s]${N}: " "$q" "$def"; else printf "  ${ARROW} ${B}%s${N}: " "$q"; fi
      read_in v; v=${v:-$def}
    fi
    v=$(printf '%s' "$v" | tr -d '[:space:]')
    if [ -z "$val" ] || "$val" "$v"; then printf -v "$var" '%s' "$v"; return 0; fi
    [ "$YES" = 1 ] && die "Valoare invalidă pentru: $q ($v)"
    printf "     ${R}Valoare invalidă, încearcă din nou.${N}\n"
  done
}
ask_yn() {  # ask_yn "Întrebare" y|n
  local q=$1 def=$2 v hint
  [ "$YES" = 1 ] && { [ "$def" = y ]; return; }
  [ "$def" = y ] && hint="D/n" || hint="d/N"
  printf "  ${ARROW} ${B}%s${N} ${D}[%s]${N}: " "$q" "$hint"; read_in v
  v=$(printf '%s' "${v:-$def}" | tr 'A-Z' 'a-z')
  case "$v" in d|da|y|yes) return 0 ;; *) return 1 ;; esac
}
ask_pass() {  # ask_pass VAR  (Enter = generate)
  local var=$1 p1 p2
  if [ "$YES" = 1 ]; then printf -v "$var" '%s' "${MP_ADMIN_PASS:-$(gen_pass)}"; return; fi
  while true; do
    printf "  ${ARROW} ${B}Parolă admin${N} ${D}[Enter = generez una sigură]${N}: "; read_in -s p1; echo
    if [ -z "$p1" ]; then printf -v "$var" '%s' "$(gen_pass)"; printf "     ${G}Parolă generată automat (o vezi la final).${N}\n"; return; fi
    [ ${#p1} -ge 8 ] || { printf "     ${R}Minim 8 caractere.${N}\n"; continue; }
    printf "  ${ARROW} ${B}Confirmă parola${N}: "; read_in -s p2; echo
    [ "$p1" = "$p2" ] && { printf -v "$var" '%s' "$p1"; return; }
    printf "     ${R}Parolele nu coincid.${N}\n"
  done
}
gen_pass() { tr -dc 'A-Za-z0-9' < /dev/urandom | head -c 16; }
is_fqdn()  { [[ "$1" =~ ^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$ ]]; }
is_fqdn_or_empty() { [ -z "$1" ] || is_fqdn "$1"; }
is_ip()    { [[ "$1" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]]; }
is_user()  { [[ "$1" =~ ^[A-Za-z0-9._@-]{3,64}$ ]]; }
is_local_or_empty() { [ -z "$1" ] || [[ "$1" =~ ^[a-z0-9]([a-z0-9._+-]{0,62}[a-z0-9])?$ ]]; }
resolve()  { getent ahostsv4 "$1" 2>/dev/null | awk '{print $1}' | sort -u | tr '\n' ' ' | sed 's/ $//'; }
lower()    { printf '%s' "$1" | tr 'A-Z' 'a-z'; }

spinner_run() {  # spinner_run "Text" command...
  local msg=$1; shift
  local log; log=$(mktemp)
  "$@" >"$log" 2>&1 </dev/null &
  local pid=$! i=0 frames='⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏'
  while kill -0 "$pid" 2>/dev/null; do
    printf "\r  ${P}%s${N}  %s" "${frames:i++%10:1}" "$msg"; sleep 0.12
  done
  wait "$pid"; local rc=$?
  if [ $rc = 0 ]; then printf "\r\033[K  ${OK}  %s\n" "$msg"; else printf "\r\033[K  ${FAIL}  %s\n" "$msg"; sed 's/^/       /' "$log" | tail -8; fi
  rm -f "$log"; return $rc
}

PORTS="25 80 443 465 587 993 143 995 110 4190 8443"
fw_setup() {
  apt-get install -y -qq ufw >/dev/null
  local sp; sp=$(sshd -T 2>/dev/null | awk '/^port /{print $2}' | head -1)
  ufw allow "${sp:-22}/tcp" >/dev/null; ufw allow 22/tcp >/dev/null
  for p in $PORTS; do ufw allow "$p/tcp" >/dev/null; done
  ufw --force enable >/dev/null
}

run_install() {  # runs install.sh (MP_* variables come from the caller) and shows every step
LOG=/var/log/mailpanel-install.log
: > "$LOG"
bash "$SRC/install.sh" >>"$LOG" 2>&1 </dev/null &
PID=$!
frames='⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏'; i=0; last=""; shown=0
while kill -0 "$PID" 2>/dev/null; do
  mapfile -t steps < <(grep '^>>> ' "$LOG" | sed 's/^>>> //')
  while [ $((shown + 1)) -lt ${#steps[@]} ]; do   # every finished step gets its own line
    printf "\r\033[K  ${OK}  %s\n" "${steps[$shown]}"; shown=$((shown + 1))
  done
  [ ${#steps[@]} -gt 0 ] && last=${steps[$((${#steps[@]} - 1))]}
  printf "\r\033[K  ${P}%s${N}  %s" "${frames:i++%10:1}" "${last:-Pornire…}"
  sleep 0.12
done
mapfile -t steps < <(grep '^>>> ' "$LOG" | sed 's/^>>> //')
while [ $((shown + 1)) -lt ${#steps[@]} ]; do printf "\r\033[K  ${OK}  %s\n" "${steps[$shown]}"; shown=$((shown + 1)); done
[ ${#steps[@]} -gt 0 ] && last=${steps[$((${#steps[@]} - 1))]}
wait "$PID"; RC=$?
if [ $RC != 0 ]; then
  printf "\r\033[K  ${FAIL}  %s\n\n" "$last"
  tail -15 "$LOG" | sed 's/^/       /'
  die "Instalarea a eșuat. Log complet: $LOG"
fi
printf "\r\033[K  ${OK}  %s\n" "$last"
}

update_only() {
  section "↻" "Actualizare MailPanel"
  [ -f /etc/mailpanel/config.json ] || die "Nu există o instalare MailPanel pe acest server. Rulează installerul fără --update."
  info "Setările, domeniile, adresele, mailurile și conturile de admin rămân neschimbate."
  echo
  run_install
  if command -v ufw >/dev/null && ufw status 2>/dev/null | grep -q "Status: active"; then
    spinner_run "Firewall: porturi deschise ($PORTS)" bash -c 'for p in '"$PORTS"'; do ufw allow "$p/tcp" >/dev/null; done' || true
  fi
  local h; h=$(python3 -c "import json;print(json.load(open('/etc/mailpanel/config.json')).get('hostname',''))" 2>/dev/null)
  echo
  printf "  ${G}${B}Actualizare completă${N} ${D}(v%s)${N}\n\n" "$VERSION"
  local au; au=$(grep '^AUTO_UPDATE' "$LOG" | tail -1 | awk '{print $2}')
  printf "  ${B}Versiune${N}          %s\n" "$(cat /opt/mailpanel/VERSION 2>/dev/null)"
  printf "  ${B}Actualizări auto${N}  %s\n" "$([ "$au" = enabled ] && echo 'pornite (zilnic, noaptea)' || echo 'oprite  (pornește-le cu: mailctl auto-update on)')"
  printf "  ${B}Actualizare manuală${N} mailctl update   ${D}(sau din panou: Server & SSL → Actualizări)${N}\n\n"
}

main() {
# ---------- get the application files ----------
WORK=$(mktemp -d /tmp/mailpanel-setup.XXXXXX)
trap 'rm -rf "$WORK"' EXIT
SELF=$0
if [ -f "$SELF" ] && grep -qa '^__MAILPANEL_PAYLOAD__$' "$SELF" 2>/dev/null; then
  sed '1,/^__MAILPANEL_PAYLOAD__$/d' "$SELF" | base64 -d | tar xz -C "$WORK" 2>/dev/null || die "Arhiva din installer este coruptă. Descarcă din nou fișierul."
  SRC="$WORK/mailpanel"
elif [ -f "$SELF" ] && [ -f "$(dirname "$SELF")/install.sh" ] && [ -d "$(dirname "$SELF")/app" ]; then
  SRC=$(cd "$(dirname "$SELF")" && pwd)
else
  # started from a URL: download the latest version from GitHub
  [ "$(id -u)" = 0 ] || die "Rulează installerul ca root (pune sudo în fața lui bash)."
  printf "  ${C}i${N}  Descarc MailPanel de pe github.com/%s …\n" "$MP_REPO"
  if ! command -v curl >/dev/null; then
    apt-get update -qq >/dev/null 2>&1; apt-get install -y -qq curl ca-certificates >/dev/null 2>&1 </dev/null
  fi
  # pin the exact commit, so the installed version is known (used by mailpanel-update)
  local ref=${MP_REF:-}
  [ -n "$ref" ] || ref=$(curl -fsS --max-time 20 -H 'Accept: application/vnd.github.sha' \
      "https://api.github.com/repos/$MP_REPO/commits/$MP_BRANCH" 2>/dev/null | grep -Eo '^[0-9a-f]{40}$' || true)
  export MP_COMMIT=$ref MP_REPO MP_BRANCH
  local url="https://github.com/$MP_REPO/archive/${ref:-refs/heads/$MP_BRANCH}.tar.gz"
  if command -v curl >/dev/null; then curl -fsSL "$url" | tar xz -C "$WORK"
  else wget -qO- "$url" | tar xz -C "$WORK"; fi
  SRC=$(dirname "$(ls -d "$WORK"/*/install.sh 2>/dev/null | head -1)")
  [ -f "$SRC/install.sh" ] || die "Descărcarea de pe GitHub a eșuat ($url)."
fi

# =====================================================================
if [ "$UNINSTALL" = 1 ]; then
  [ "$(id -u)" = 0 ] || die "Rulează ca root (pune sudo în fața lui bash)."
  [ -f "$SRC/bin/mailpanel-uninstall" ] || die "Scriptul de dezinstalare lipsește din această versiune."
  bash "$SRC/bin/mailpanel-uninstall" "${UNARGS[@]}"
  return $?
fi
banner
[ "$(id -u)" = 0 ] || die "Rulează installerul ca root:  sudo bash $0"
if [ "$UPDATE" = 1 ]; then update_only; return 0; fi

section "01" "Verificare sistem"
. /etc/os-release 2>/dev/null || true
case "${ID:-}-${VERSION_ID:-}" in
  ubuntu-22.04|ubuntu-24.04|debian-12) good "Sistem: ${PRETTY_NAME}" ;;
  *) warn "Sistem netestat: ${PRETTY_NAME:-necunoscut}. Recomandat: Ubuntu 22.04/24.04 sau Debian 12."
     ask_yn "Continui oricum?" n || exit 1 ;;
esac
MEM=$(awk '/MemTotal/{print int($2/1024)}' /proc/meminfo)
[ "$MEM" -ge 900 ] && good "Memorie RAM: ${MEM} MB" || warn "Memorie RAM: ${MEM} MB (recomandat minim 1 GB)"
DISK=$(df -Pm / | awk 'NR==2{print $4}')
[ "$DISK" -ge 3000 ] && good "Spațiu liber: $((DISK/1024)) GB" || warn "Spațiu liber mic: ${DISK} MB"
BUSY=$(ss -tlnpH 2>/dev/null | awk '$4 ~ /:(80|443|25)$/' | grep -vE 'nginx|master|"postfix' | head -3 || true)
if [ -n "$BUSY" ]; then
  warn "Porturile 25/80/443 sunt folosite de alt program:"; printf "       %s\n" "$BUSY"
  warn "Oprește-l (ex: apache2) înainte, altfel instalarea va eșua."
  ask_yn "Continui?" n || exit 1
fi
EXISTING=0
if [ -f /etc/mailpanel/config.json ]; then
  EXISTING=1
  cfgv() { python3 -c "import json,sys;print(json.load(open('/etc/mailpanel/config.json')).get(sys.argv[1],''))" "$1" 2>/dev/null; }
  good "Instalare existentă detectată: se actualizează, datele și mailurile rămân intacte."
fi

section "02" "Domenii și adrese de acces"
info "Alege domeniul principal. Pe baza lui îți propun adresele serverului."
info "Pentru fiecare adresă vei crea în DNS o înregistrare de tip A către IP-ul acestui server."
echo
if [ "$EXISTING" = 1 ]; then
  DEF_HOST=$(cfgv hostname); DEF_WEB=$(cfgv webmail_host); DEF_ADM=$(cfgv admin_host)
  DEF_DOM=${MP_DOMAIN:-${DEF_HOST#*.}}
else
  DEF_DOM=${MP_DOMAIN:-}
fi
ask "Domeniul principal (ex: firma.ro)" "$DEF_DOM" DOMAIN is_fqdn
DOMAIN=$(lower "$DOMAIN")
ask "Hostname server mail (MX)" "${MP_HOST:-${DEF_HOST:-mail.$DOMAIN}}" HOST is_fqdn
ask "Adresa pentru Webmail" "${MP_WEBMAIL_HOST:-${DEF_WEB:-$HOST}}" WEBMAIL_HOST is_fqdn
ask "Adresa pentru Panoul admin" "${MP_ADMIN_HOST:-${DEF_ADM:-admin.$DOMAIN}}" ADMIN_HOST is_fqdn_or_empty
HOST=$(lower "$HOST"); WEBMAIL_HOST=$(lower "$WEBMAIL_HOST"); ADMIN_HOST=$(lower "$ADMIN_HOST")
if [ -n "$ADMIN_HOST" ] && { [ "$ADMIN_HOST" = "$WEBMAIL_HOST" ]; }; then
  warn "Panoul admin trebuie să aibă altă adresă decât webmail-ul. Va fi disponibil doar pe portul 8443."
  ADMIN_HOST=""
fi

section "03" "Rețea"
DETECTED_IP=$(curl -s -4 --max-time 8 https://api.ipify.org || curl -s -4 --max-time 8 https://ifconfig.me || true)
DEF_IP=${MP_PUBLIC_IP:-${DETECTED_IP:-$(hostname -I | awk '{print $1}')}}
ask "IP public al serverului" "$DEF_IP" PUBIP is_ip

section "04" "Cont administrator"
KEEP_ADMIN=0
if [ "$EXISTING" = 1 ]; then
  if [ "$YES" = 1 ]; then [ -n "${MP_ADMIN_PASS:-}" ] || KEEP_ADMIN=1
  else ask_yn "Setezi acum un utilizator/parolă de admin? (Nu = păstrez conturile existente)" n || KEEP_ADMIN=1; fi
fi
if [ $KEEP_ADMIN = 1 ]; then
  ADMIN_USER=""; ADMIN_PASS=""; good "Conturile de admin existente rămân neschimbate."
else
  ask "Utilizator admin" "${MP_ADMIN_USER:-admin}" ADMIN_USER is_user
  ask_pass ADMIN_PASS
fi

section "05" "Opțiuni"
FW=0; SETHOST=1; ADD_DOMAIN=0; FIRST_BOX=""; AUTOUPD=${MP_AUTO_UPDATE:-1}
ask_yn "Activez firewall-ul (UFW) cu porturile necesare deschise? (SSH rămâne deschis)" y && FW=1
if [ -z "${MP_AUTO_UPDATE:-}" ]; then
  ask_yn "Actualizări automate de pe GitHub (verificare zilnică, noaptea)?" y && AUTOUPD=1 || AUTOUPD=0
fi
ask_yn "Setez numele sistemului (hostname) la $HOST?" y || SETHOST=0
if ask_yn "Adaug domeniul $DOMAIN în panou acum?" y; then
  ADD_DOMAIN=1
  ask "Creez și o primă adresă? scrie numele (ex: contact) sau Enter pentru nu" "${MP_FIRST_MAILBOX:-}" FIRST_BOX is_local_or_empty
fi

# ---------- summary ----------
section "06" "Rezumat"
printf "  %-22s ${B}%s${N}\n" "Server mail (MX):" "$HOST" "Webmail:" "https://$WEBMAIL_HOST" \
  "Panou admin:" "${ADMIN_HOST:+https://$ADMIN_HOST  +  }https://$PUBIP:8443" "IP public:" "$PUBIP" \
  "Admin:" "${ADMIN_USER:-(conturile existente)}" "Firewall:" "$([ $FW = 1 ] && echo activ || echo neschimbat)" \
  "Actualizări automate:" "$([ "$AUTOUPD" = 1 ] && echo da || echo nu)"
[ $ADD_DOMAIN = 1 ] && printf "  %-22s ${B}%s${N}\n" "Domeniu adăugat:" "$DOMAIN${FIRST_BOX:+  (adresa $FIRST_BOX@$DOMAIN)}"
echo
ask_yn "Pornesc instalarea?" y || { echo; info "Instalare anulată."; exit 0; }

# ---------- pre-flight checks ----------
section "07" "Verificări DNS și rețea"
DNS_OK=1; LE_NAMES=(); SEEN=" "
for h in "$HOST" "$WEBMAIL_HOST" ${ADMIN_HOST:+"$ADMIN_HOST"}; do
  [[ "$SEEN" == *" $h "* ]] && continue
  SEEN="$SEEN$h "
  got=$(resolve "$h")
  if [[ " $got " == *" $PUBIP "* ]]; then good "$h → $PUBIP"; LE_NAMES+=("$h")
  else bad "$h → ${got:-nu există în DNS}  (trebuie: A $PUBIP)"; DNS_OK=0; fi
done
if timeout 7 bash -c 'exec 3<>/dev/tcp/gmail-smtp-in.l.google.com/25' 2>/dev/null; then
  good "Portul 25 spre internet este deschis (poți trimite mail)"
else
  warn "Portul 25 spre internet pare BLOCAT de furnizorul VPS. Cere deblocarea lui, altfel nu poți trimite mail."
fi
[ $DNS_OK = 1 ] || warn "Unele adrese nu pointează încă spre server. Continui; certificatul SSL îl poți lua după aceea din panou."

# ---------- install ----------
section "08" "Instalare"
export MP_HOST=$HOST MP_WEBMAIL_HOST=$WEBMAIL_HOST MP_ADMIN_HOST=$ADMIN_HOST MP_PUBLIC_IP=$PUBIP \
  MP_ADMIN_USER=$ADMIN_USER MP_ADMIN_PASS=$ADMIN_PASS MP_SET_HOSTNAME=$SETHOST MP_AUTO_UPDATE=$AUTOUPD
run_install
GEN=$(grep '^ADMIN_GENERATED' "$LOG" | tail -1 || true)
if [ -n "$GEN" ]; then ADMIN_USER=$(echo "$GEN" | awk '{print $2}'); ADMIN_PASS=$(echo "$GEN" | awk '{print $3}'); fi

if [ $FW = 1 ]; then
  spinner_run "Firewall activ (SSH + porturile de mail și web)" fw_setup || warn "Firewall-ul nu a putut fi configurat."
fi

if [ $ADD_DOMAIN = 1 ]; then
  if /opt/mailpanel/bin/mailctl list 2>/dev/null | grep -qx "$DOMAIN\( .*\)\?"; then good "Domeniul $DOMAIN există deja în panou"
  else spinner_run "Domeniul $DOMAIN adăugat (cheie DKIM generată)" /opt/mailpanel/bin/mailctl domain-add "$DOMAIN" || true; fi
  if [ -n "$FIRST_BOX" ]; then
    BOX_PASS=$(gen_pass)
    spinner_run "Adresa $FIRST_BOX@$DOMAIN creată" /opt/mailpanel/bin/mailctl mailbox-add "$FIRST_BOX@$DOMAIN" "$BOX_PASS" || BOX_PASS=""
  fi
fi

SSL_OK=0
if [ ${#LE_NAMES[@]} -gt 0 ] && [ "${LE_NAMES[0]}" = "$HOST" ]; then
  spinner_run "Certificat SSL Let's Encrypt pentru: ${LE_NAMES[*]}" /opt/mailpanel/bin/mp-helper ssl "${LE_NAMES[@]}" && SSL_OK=1
fi
[ $SSL_OK = 1 ] || warn "Certificat temporar (self-signed). După ce DNS-ul e gata: Panou admin → Server & SSL → Obține certificat."

# ---------- final ----------
DKIM=""
[ $ADD_DOMAIN = 1 ] && DKIM=$(/opt/mailpanel/bin/mp-helper dkim-show "$DOMAIN" 2>/dev/null | grep -o '"[^"]*"' | tr -d '"\n' || true)
INFO=/root/mailpanel-info.txt
{
  echo "MailPanel - date de acces ($(date '+%d.%m.%Y %H:%M'))"
  echo
  echo "Panou admin : ${ADMIN_HOST:+https://$ADMIN_HOST/  sau  }https://$PUBIP:8443/"
  echo "Webmail     : https://$WEBMAIL_HOST/"
  [ -n "$ADMIN_USER" ] && echo "Utilizator  : $ADMIN_USER" && echo "Parolă      : $ADMIN_PASS"
  [ -n "${BOX_PASS:-}" ] && echo "Prima adresă: $FIRST_BOX@$DOMAIN  /  parola: $BOX_PASS"
  echo
  echo "Înregistrări DNS necesare (la furnizorul domeniului $DOMAIN):"
  for h in $(printf '%s\n' "$HOST" "$WEBMAIL_HOST" $ADMIN_HOST | sort -u); do printf "  A     %-34s %s\n" "$h" "$PUBIP"; done
  if [ $ADD_DOMAIN = 1 ]; then
    printf "  MX    %-34s %s (prioritate 10)\n" "$DOMAIN" "$HOST"
    printf "  TXT   %-34s %s\n" "$DOMAIN" "v=spf1 mx a:$HOST ip4:$PUBIP ~all"
    printf "  TXT   %-34s %s\n" "_dmarc.$DOMAIN" "v=DMARC1; p=quarantine; rua=mailto:postmaster@$DOMAIN; fo=1"
    [ -n "$DKIM" ] && printf "  TXT   %-34s %s\n" "mail._domainkey.$DOMAIN" "$DKIM"
  fi
  echo "  PTR   $PUBIP -> $HOST   (se setează din panoul furnizorului VPS: Reverse DNS)"
  echo
  echo "Pentru alte domenii: Panou admin → Domenii → Conectează un domeniu nou."
} > "$INFO"
chmod 600 "$INFO"

echo
printf "  ${G}${B}╭──────────────────────────────────────────────────────────────────╮${N}\n"
printf "  ${G}${B}│${N}  ${B}${W}Instalare completă!${N}                                              ${G}${B}│${N}\n"
printf "  ${G}${B}╰──────────────────────────────────────────────────────────────────╯${N}\n\n"
[ -n "$ADMIN_HOST" ] && printf "  ${B}Panou admin${N}   ${C}https://%s/${N}\n" "$ADMIN_HOST" || printf "  ${B}Panou admin${N}\n"
printf "  ${D}              https://%s:8443/  (merge oricând, și prin IP)${N}\n" "$PUBIP"
printf "  ${B}Webmail${N}       ${C}https://%s/${N}\n" "$WEBMAIL_HOST"
if [ -n "$ADMIN_USER" ]; then
  printf "  ${B}Utilizator${N}    %s\n" "$ADMIN_USER"
  printf "  ${B}Parolă${N}        ${Y}%s${N}\n" "$ADMIN_PASS"
fi
[ -n "${BOX_PASS:-}" ] && printf "  ${B}Prima adresă${N}  %s  ${D}parola:${N} ${Y}%s${N}\n" "$FIRST_BOX@$DOMAIN" "$BOX_PASS"
echo
printf "  ${B}Pune în DNS-ul domeniului %s:${N}\n" "$DOMAIN"
sed -n '/^Înregistrări DNS/,/^$/p' "$INFO" | tail -n +2 | sed "s/^/  /"
printf "  ${D}Toate datele sunt salvate în %s (doar root le poate citi).${N}\n" "$INFO"
printf "  ${D}În panou, la fiecare domeniu, butonul „Verifică DNS acum” îți arată ce mai lipsește.${N}\n"
printf "  ${D}Actualizare oricând: ${N}mailctl update${D}   (automat zilnic: %s)${N}\n\n" "$([ "$AUTOUPD" = 1 ] && echo pornit || echo oprit)"
}

main "$@"
exit 0
