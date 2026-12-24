#!/usr/bin/env bash
# Installs the read-only MCP server beside Aloha-Bot. The bot is not restarted or changed.
#   setup.sh             install, or update and issue a NEW token
#   setup.sh --remove    uninstall completely
set -euo pipefail
umask 022

SITE_IP="${SITE_IP:-70.34.220.234}"
LIB=/usr/local/lib/aloha-mcp
UNIT=/etc/systemd/system/aloha-mcp.service
ENV_FILE=/etc/aloha-mcp.env
SNIPPET=/etc/nginx/snippets/aloha-mcp.conf
HERE="$(cd "$(dirname "$0")" && pwd)"
say() { printf '[mcp] %s\n' "$*"; }
die() { printf '[mcp] EROARE: %s\n' "$*" >&2; exit 1; }
[ "$(id -u)" -eq 0 ] || die "rulează ca root."

SITE="$(grep -RlE "server_name[[:space:]]+$SITE_IP;" /etc/nginx/sites-enabled /etc/nginx/conf.d 2>/dev/null | head -1 || true)"
[ -n "$SITE" ] || die "nu găsesc site-ul Nginx pentru $SITE_IP."
SITE="$(readlink -f "$SITE")"
BACKUP="/root/nginx-inainte-de-mcp.conf"

if [ "${1:-}" = "--remove" ]; then
  sed -i '\#include /etc/nginx/snippets/aloha-mcp.conf;#d' "$SITE"
  nginx -t -q && systemctl reload nginx
  systemctl disable --now aloha-mcp 2>/dev/null || true
  rm -rf "$UNIT" "$ENV_FILE" "$SNIPPET" "$LIB"
  systemctl daemon-reload
  id alohamcp >/dev/null 2>&1 && userdel alohamcp
  say "dezinstalat."; exit 0
fi

python3 -m py_compile "$HERE/aloha_mcp.py" || die "fișierul serverului este stricat."
id alohamcp >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin alohamcp
install -d -m 0755 "$LIB"
install -m 0644 -o root -g root "$HERE/aloha_mcp.py" "$LIB/aloha_mcp.py"

# Only the hash is stored; the token itself is shown once, at the end.
TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(36))')"
( umask 077; printf 'ALOHA_MCP_TOKEN_SHA256=%s\n' "$(printf %s "$TOKEN" | sha256sum | cut -d' ' -f1)" > "$ENV_FILE" )

cat > "$UNIT" <<'UNITEOF'
[Unit]
Description=Aloha-Bot read-only MCP server
After=network-online.target

[Service]
User=alohamcp
Group=alohamcp
SupplementaryGroups=alohabot systemd-journal
EnvironmentFile=/etc/aloha-mcp.env
ExecStart=/usr/bin/python3 /usr/local/lib/aloha-mcp/aloha_mcp.py
Restart=always
RestartSec=5
MemoryMax=200M
CPUQuota=50%
TasksMax=40
NoNewPrivileges=true
CapabilityBoundingSet=
ProtectSystem=strict
ProtectHome=read-only
PrivateTmp=true
PrivateDevices=true
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectControlGroups=true
RestrictSUIDSGID=true
RestrictAddressFamilies=AF_UNIX AF_INET
IPAddressDeny=any
IPAddressAllow=localhost 100.119.133.60
InaccessiblePaths=-/etc/aloha-bot -/home/alohabot/.ssh -/root -/var/lib/aloha-bot/backups

[Install]
WantedBy=multi-user.target
UNITEOF

install -d -m 0755 /etc/nginx/snippets
cat > "$SNIPPET" <<'NGINXEOF'
location = /mcp {
    # Anthropic's published outbound addresses; everyone else gets 403 before the token is even read.
    allow 160.79.104.0/21;
    allow 153.61.208.0/20;
    deny all;
    client_max_body_size 64k;
    proxy_pass http://127.0.0.1:8090;
    proxy_set_header Host $host;
    proxy_read_timeout 120s;
}
NGINXEOF

systemctl daemon-reload
systemctl enable -q aloha-mcp
systemctl restart aloha-mcp

say "probez fiecare unealtă, sub utilizatorul și restricțiile serviciului"
systemd-run --quiet --wait --pipe --collect -p User=alohamcp -p "SupplementaryGroups=alohabot systemd-journal" \
  -p ProtectSystem=strict -p ProtectHome=read-only -p NoNewPrivileges=true \
  -p "InaccessiblePaths=-/etc/aloha-bot -/home/alohabot/.ssh -/root" \
  /usr/bin/python3 "$LIB/aloha_mcp.py" --check || die "o unealtă nu merge; Nginx NU a fost modificat."

code() { curl -s -o /dev/null -w '%{http_code}' -m 10 "$@" || true; }
PING='{"jsonrpc":"2.0","id":1,"method":"ping"}'
for _ in 1 2 3 4 5 6 7 8 9 10; do [ "$(code http://127.0.0.1:8090/mcp)" = 405 ] && break; sleep 0.5; done
[ "$(code -d "$PING" http://127.0.0.1:8090/mcp)" = 401 ] || die "serverul nu cere token; Nginx NU a fost modificat."
[ "$(printf 'header = "Authorization: Bearer %s"\n' "$TOKEN" | code -K - -d "$PING" http://127.0.0.1:8090/mcp)" = 200 ] \
  || die "tokenul nu este acceptat; Nginx NU a fost modificat."

if ! grep -q 'snippets/aloha-mcp.conf' "$SITE"; then
  cp -p "$SITE" "$BACKUP"
  sed -i -E "0,/server_name[[:space:]]+$SITE_IP;/s##&\n    include /etc/nginx/snippets/aloha-mcp.conf;#" "$SITE"
  if ! nginx -t -q; then cp -p "$BACKUP" "$SITE"; die "Nginx a refuzat configurația; am pus-o la loc pe cea veche."; fi
fi
nginx -t -q && systemctl reload nginx
sleep 1
[ "$(code -k -d "$PING" "https://127.0.0.1/mcp" -H "Host: $SITE_IP")" = 403 ] && say "accesul din afara Claude este respins (403)"
[ "$(code -k "https://127.0.0.1/" -H "Host: $SITE_IP")" = 200 ] && say "dashboardul merge în continuare"
say "botul: $(systemctl is-active aloha-bot-api)"
cat <<DONE

[mcp] OK. Datele pentru conector:

  URL:    https://$SITE_IP/mcp
  Token:  $TOKEN

Tokenul se arată doar acum. Pune-l numai în ecranul conectorului, NU în chat.
DONE
