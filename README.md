# MailPanel

Server de mail complet, multi-domeniu, cu **webmail** și **panou de administrare**. Se instalează cu o singură comandă pe un VPS curat.

- Adaugi oricâte domenii și oricâte adrese de email pe fiecare
- Panou admin separat de webmail, cu temă luminoasă și întunecată
- Fiecare adresă poate fi **activă**, **suspendată** (fără login, dar primește mail) sau **blocată**
- Acțiuni în masă, redirecționări / aliasuri, catch-all, cote de spațiu
- DKIM generat automat pentru fiecare domeniu și verificare DNS live (MX, SPF, DKIM, DMARC, A, PTR)
- Certificat SSL gratuit Let's Encrypt, reînnoit automat
- Webmail: dosare, căutare, atașamente, răspuns / redirecționare, ciorne, spam, semnătură
- Merge și cu Outlook, Thunderbird și telefonul (IMAP 993, SMTP 465 / 587)
- Protecție anti brute-force (fail2ban), anti-spoofing și CSRF

## Instalare

Pe un VPS curat cu **Ubuntu 22.04 / 24.04** sau **Debian 12**, ca root:

```bash
curl -fsSL https://raw.githubusercontent.com/andreifaraonul/mailpanel/main/setup.sh | sudo bash
```

Asistentul te întreabă:

1. domeniul principal (ex: `firma.ro`)
2. adresa serverului de mail (implicit `mail.firma.ro`), adresa pentru webmail și adresa pentru panoul admin (implicit `admin.firma.ro`)
3. IP-ul public (îl detectează singur)
4. utilizatorul și parola de admin (Enter = parolă generată)
5. dacă activează firewall-ul și dacă adaugă domeniul și o primă adresă

Asistentul verifică dacă adresele pointează deja spre server și dacă portul 25 e deschis. Apoi instalează totul și, dacă DNS-ul e gata, pune automat certificatul SSL. La final afișează linkurile, contul și exact ce înregistrări DNS trebuie puse. Toate datele se salvează în `/root/mailpanel-info.txt`.

### Înainte de instalare (recomandat)

La furnizorul domeniului, creează înregistrări **A** către IP-ul VPS-ului pentru:

| Nume | Tip | Valoare |
|---|---|---|
| `mail.firma.ro` | A | IP-ul VPS-ului |
| `admin.firma.ro` | A | IP-ul VPS-ului |

Din panoul furnizorului VPS, setează și **Reverse DNS (PTR)** pentru IP → `mail.firma.ro`.

> Unii furnizori de VPS blochează implicit portul 25 (trimitere mail). Installerul te avertizează; în cazul ăsta cere deblocarea de la suport.

### Fără întrebări (automatizare)

```bash
curl -fsSL https://raw.githubusercontent.com/andreifaraonul/mailpanel/main/setup.sh \
  | sudo MP_DOMAIN=firma.ro MP_ADMIN_USER=admin MP_ADMIN_PASS='ParolaMea123' bash -s -- --yes
```

Variabile disponibile: `MP_DOMAIN`, `MP_HOST`, `MP_WEBMAIL_HOST`, `MP_ADMIN_HOST`, `MP_PUBLIC_IP`, `MP_ADMIN_USER`, `MP_ADMIN_PASS`, `MP_FIRST_MAILBOX`.

### Actualizare

Rulează din nou aceeași comandă. Datele, domeniile și mailurile rămân neatinse.

## După instalare

| | Adresă |
|---|---|
| Panou admin | `https://admin.firma.ro/` sau `https://IP:8443/` |
| Webmail | `https://mail.firma.ro/` |

În panou: **Domenii → Conectează un domeniu nou**, apoi pune în DNS înregistrările afișate și apasă **Verifică DNS acum**.

### Linie de comandă (opțional)

```bash
mailctl list                          # domenii, adrese, redirecționări
mailctl dns firma.ro                  # înregistrările DNS necesare
mailctl mailbox-passwd user@firma.ro  # resetare parolă
mailctl admin-passwd admin            # resetare parolă panou
```

## Porturi

`25` SMTP · `465` SMTPS · `587` Submission · `993` IMAPS · `143` IMAP · `80`/`443` web · `8443` panou admin

## Componente

Postfix + Dovecot + OpenDKIM pentru transportul mailurilor, nginx, iar aplicația (panou + webmail) e scrisă în Python / Flask, cu bază de date SQLite.

## Single-file installer

`bash build.sh` generează `dist/mailpanel-setup.sh`: un singur fișier cu toată aplicația inclusă, util pentru servere fără acces la GitHub.
