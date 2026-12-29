#!/usr/bin/env bash
# Installs the ask service on a Debian or Ubuntu server:   sudo bash install.sh ask.example.org
# Without a domain, <address with dashes>.sslip.io works too, for example 203-0-113-5.sslip.io.
# It asks for the API key once and keeps it in a file that only root can read. Run it again to change the key or to update.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo 'Run it with sudo.'; exit 1; }
domain=${1:?'Give the domain: sudo bash install.sh ask.example.org'}
[[ $domain =~ ^[A-Za-z0-9.-]+$ ]] || { echo 'That is not a domain.'; exit 1; }
here=$(cd "$(dirname "$0")" && pwd)
port=8765 app=/opt/litebench-ask settings=/etc/litebench-ask.env

# Only what is missing, so that nothing else on the server is updated or restarted.
missing=(); for p in python3-venv curl openssl; do dpkg -s "$p" >/dev/null 2>&1 || missing+=("$p"); done
[ ${#missing[@]} -eq 0 ] || { apt-get update -q && apt-get install -yq "${missing[@]}"; }
id litebench-ask >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin litebench-ask
mkdir -p "$app"
cp "$here/litebench_ask.py" "$here/requirements.txt" "$app/"
[ -d "$app/venv" ] || python3 -m venv "$app/venv"
"$app/venv/bin/pip" install -q -r "$app/requirements.txt"

pass=$( [ -f "$settings" ] && sed -n 's/^ASK_PASS=//p' "$settings" || true)
pass=${pass:-$(openssl rand -hex 24)}
key=
if [ -t 0 ]; then read -rsp 'API key (not shown, empty keeps the present one): ' key; echo; fi
key=${key:-$( [ -f "$settings" ] && sed -n 's/^ANTHROPIC_API_KEY=//p' "$settings" || true)}
(umask 077; printf 'ANTHROPIC_API_KEY=%s\nASK_PASS=%s\nASK_PORT=%s\nASK_PER_MINUTE=10\nASK_PER_DAY=300\n' "$key" "$pass" "$port" > "$settings")

cat > /etc/systemd/system/litebench-ask.service <<UNIT
[Unit]
Description=LiteBench ask service
After=network-online.target
[Service]
EnvironmentFile=$settings
ExecStart=$app/venv/bin/python $app/litebench_ask.py
User=litebench-ask
Restart=on-failure
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
MemoryMax=300M
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
if [ -n "$key" ]; then
    systemctl enable -q litebench-ask
    systemctl restart litebench-ask
    for _ in 1 2 3 4 5 6 7 8 9 10; do curl -fsS "http://127.0.0.1:$port/health" >/dev/null 2>&1 && break; sleep 1; done
    curl -fsS "http://127.0.0.1:$port/health" >/dev/null || { journalctl -u litebench-ask -n 20 --no-pager; exit 1; }
else
    echo 'No API key yet, so the service is not started. Run this script again in a terminal to enter it.'
fi

# HTTPS. An nginx or Apache that is already there is not touched. A Caddy gets one more site: its settings are saved first,
# checked before they are used, and put back when the check fails.
if ss -ltnH '( sport = :80 or sport = :443 )' | grep -q . && ! systemctl is-active -q caddy; then
    echo "Another web server uses port 80 or 443. Add this to its settings for $domain, with a certificate:"
    echo "    location /ask { proxy_pass http://127.0.0.1:$port; proxy_set_header X-Forwarded-For \$remote_addr; proxy_read_timeout 120s; client_max_body_size 300k; }"
else
    command -v caddy >/dev/null || apt-get install -yq caddy
    main=/etc/caddy/Caddyfile site=/etc/caddy/sites/litebench-ask.caddy
    want=$(printf '%s {\n    reverse_proxy 127.0.0.1:%s\n}' "$domain" "$port")
    if [ "$(cat "$site" 2>/dev/null)" != "$want" ] || ! grep -qs 'import sites/\*.caddy' "$main"; then
        saved=$main.before-litebench-$(date +%Y%m%d%H%M%S)
        cp -p "$main" "$saved"
        mkdir -p /etc/caddy/sites
        printf '%s\n' "$want" > "$site"
        grep -qs 'import sites/\*.caddy' "$main" || printf '\nimport sites/*.caddy\n' >> "$main"
        if ! caddy validate --config "$main" --adapter caddyfile >/dev/null 2>&1 || ! systemctl reload-or-restart caddy; then
            cp -p "$saved" "$main"; rm -f "$site"
            systemctl reload caddy || true
            echo 'Caddy did not accept the new site. Its earlier settings are back.'; exit 1
        fi
        echo "The earlier Caddy settings are in $saved"
    fi
fi

echo
echo 'Save this as python/litebench/data/assistant.json before python build.py:'
printf '{"address": "https://%s/ask", "password": "%s"}\n' "$domain" "$pass"
