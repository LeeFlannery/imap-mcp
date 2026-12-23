#!/bin/sh
# Rebuild the made-up mail, start Dovecot, then the web server. Nothing is
# kept between starts.
set -eu

run=/srv/demo/run
rm -rf "$run"
mkdir -p "$run/tls" "$run/mail"

# imap-mcp verifies certificates, so the demo makes one for localhost and
# trusts that one only.
openssl req -x509 -newkey rsa:2048 -nodes -days 3650 -subj /CN=localhost \
  -addext subjectAltName=DNS:localhost \
  -keyout "$run/tls/key.pem" -out "$run/tls/cert.pem" 2>/dev/null
SSL_CERT_FILE="$run/tls/cert.pem"
DEMO_IMAP_PASSWORD="$(openssl rand -hex 24)"
export SSL_CERT_FILE DEMO_IMAP_PASSWORD

python /srv/demo/mailbox.py "$run/mail"
dovecot -F -c /srv/demo/dovecot.conf &

exec uvicorn --app-dir /srv/demo app:app --host 0.0.0.0 --port "${PORT:-10000}" --no-access-log
