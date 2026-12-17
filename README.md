# MailPanel

Server de mail complet, multi-domeniu, cu **webmail** și **panou de administrare**. Se instalează cu o singură comandă pe un VPS curat.

- Adaugi oricâte domenii și oricâte adrese de email pe fiecare
- Panou admin separat de webmail, cu temă luminoasă și întunecată
- Fiecare adresă poate fi **activă**, **suspendată** (fără login, dar primește mail) sau **blocată**
- Acțiuni în masă, redirecționări / aliasuri, catch-all, cote de spațiu
- DKIM generat automat pentru fiecare domeniu și verificare DNS live (MX, SPF, DKIM, DMARC, A, PTR)
- Certificat SSL gratuit Let's Encrypt, reînnoit automat
- Webmail: dosare, căutare, atașamente, răspuns / redirecționare, ciorne, spam, semnătură
- **Mesajele apar live**: lista și numărul de necitite se actualizează singure la câteva secunde, cu notificări pe desktop
- **De unde a venit mesajul**: serverul și IP-ul expeditorului, criptarea TLS, traseul complet, verificare SPF / DKIM / DMARC și avertizare la mesaje care pot fi false
- Mesajele text se afișează curat: linkuri clickabile, textul citat strâns, semnătura estompată
- **Poze de profil**: fiecare utilizator își pune poza din webmail (sau adminul din panou); în inbox apar pozele expeditorilor - colegii de pe server, logo-ul BIMI al firmelor, Gravatar sau sigla site-ului. Pozele apar doar la expeditorii verificați (DKIM / SPF), ca un mesaj fals să nu poată „împrumuta” poza cuiva
- **Spațiu per adresă**: în MB, GB sau TB, ori **nelimitat**; la creare, la editare sau pentru mai multe adrese deodată (și din consolă: `mailctl quota ana@firma.ro 10G`, `mailctl quota @firma.ro nelimitat`)
- **Redirecționări cu nume**: fiecare adresă de redirecționare (ex: contact@) poate avea un nume (ex: „Contact Firma”); mesajele primite prin ea sunt etichetate în webmail, iar răspunsul pleacă automat de pe adresa respectivă, cu numele ei
- **Mesaje HTML ca în Gmail**: editor cu text îngroșat / cursiv / subliniat, culori, mărimi, liste, aliniere, citat, linkuri și imagini în text (lipite, trase sau alese din calculator); se poate trece oricând la text simplu
- Tema întunecată se aplică și mesajelor: textul închis la culoare e luminat automat, iar newsletterele cu design propriu rămân neschimbate
- **Răspuns automat** (concediu / absență) cu perioadă de început și sfârșit, setat de fiecare utilizator din webmail sau de admin din panou
- **Redirecționare automată** a mailurilor primite către alte adrese (cu sau fără copie păstrată)
- Merge cu orice aplicație: Outlook, Thunderbird, Apple Mail, Gmail, telefon (**IMAP**, **POP3**, **SMTP**, **ManageSieve**)
- **Configurare automată** în Outlook (autodiscover), Thunderbird (autoconfig) și profil descărcabil pentru iPhone / iPad / Mac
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

Pe server, o singură comandă aduce ultima versiune de pe GitHub:

```bash
mailctl update            # actualizează acum (sau: mailpanel-update)
mailctl update-check      # doar verifică dacă există ceva nou
mailctl auto-update on    # actualizare automată zilnică (noaptea); "off" o oprește
```

Același lucru se face din panou: **Server & SSL → Actualizări** (verifică, actualizează, pornește / oprește actualizările automate).
Actualizările automate sunt pornite implicit la instalare. Setările, domeniile, adresele, mailurile și conturile de admin rămân neatinse.

Serverele instalate înainte de versiunea 2.3 primesc aceste comenzi după o singură actualizare manuală:

```bash
curl -fsSL https://raw.githubusercontent.com/andreifaraonul/mailpanel/main/setup.sh | sudo bash -s -- --update
```

### Dezinstalare

Șterge complet MailPanel de pe server: mailurile, adresele, domeniile, Postfix, Dovecot, OpenDKIM, webmail-ul, panoul, certificatul, regulile de firewall și utilizatorii de sistem. Înainte face o copie de siguranță în `/root` și cere confirmare (scrii `STERGE`).

```bash
mailctl uninstall --dry-run     # arată ce s-ar șterge, fără să șteargă nimic
mailctl uninstall               # dezinstalare (întreabă și cere confirmare)
```

Sau direct de pe GitHub (merge și dacă instalarea e stricată):

```bash
curl -fsSL https://raw.githubusercontent.com/andreifaraonul/mailpanel/main/setup.sh | sudo bash -s -- --uninstall
```

Opțiuni: `--dry-run` (simulare), `--no-backup` (fără copie de siguranță), `--keep-web` (păstrează nginx, fail2ban și certbot), `--yes` (fără întrebări). Dacă nginx mai servește și alte site-uri, rămâne instalat automat.

## După instalare

| | Adresă |
|---|---|
| Panou admin | `https://admin.firma.ro/` sau `https://IP:8443/` |
| Webmail | `https://mail.firma.ro/` |

În panou: **Domenii → Conectează un domeniu nou**, apoi pune în DNS înregistrările afișate și apasă **Verifică DNS acum**.

### Conectare din aplicații de mail

| Serviciu | Port | Securitate |
|---|---|---|
| IMAP | 993 (sau 143) | SSL/TLS (sau STARTTLS) |
| POP3 | 995 (sau 110) | SSL/TLS (sau STARTTLS) |
| SMTP | 465 (sau 587) | SSL/TLS (sau STARTTLS) |
| ManageSieve (filtre) | 4190 | STARTTLS |

Server: hostname-ul de mail (ex: `mail.firma.ro`). Utilizator: adresa completă. Parolă: parola adresei.
În webmail, **Conectare dispozitive** arată toate datele și oferă profilul pentru iPhone / Mac.
Pentru configurare automată, pune și înregistrările opționale `autoconfig`, `autodiscover` și SRV afișate în panou la fiecare domeniu.

### Răspuns automat și redirecționare

Webmail → **Răspuns automat**: pornești mesajul de absență, opțional cu dată de început și de sfârșit; același expeditor îl primește cel mult o dată pe zi (configurabil). Nu se răspunde la newslettere, liste sau mesaje automate. Tot acolo setezi redirecționarea către alte adrese.

Adminul poate face același lucru pentru orice adresă din panou → **Răspunsuri automate**: alegi adresa, scrii mesajul, iar pagina arată toate adresele care au răspuns automat sau redirecționare, cu butoane de editare și oprire.
Adminul poate face același lucru din panou, pe pagina fiecărei adrese.

### Linie de comandă (opțional)

```bash
mailctl list                          # domenii, adrese, redirecționări
mailctl dns firma.ro                  # înregistrările DNS necesare
mailctl mailbox-passwd user@firma.ro  # resetare parolă
mailctl admin-passwd admin            # resetare parolă panou
mailctl version                       # versiunea instalată
```

## Porturi

`25` SMTP · `465` SMTPS · `587` Submission · `993` IMAPS · `143` IMAP · `995` POP3S · `110` POP3 · `4190` ManageSieve · `80`/`443` web · `8443` panou admin

## Componente

Postfix + Dovecot (IMAP, POP3, LMTP, Sieve) + OpenDKIM pentru transportul mailurilor, nginx, iar aplicația (panou + webmail) e scrisă în Python / Flask, cu bază de date SQLite.

## Single-file installer

`bash build.sh` generează `dist/mailpanel-setup.sh`: un singur fișier cu toată aplicația inclusă, util pentru servere fără acces la GitHub.
