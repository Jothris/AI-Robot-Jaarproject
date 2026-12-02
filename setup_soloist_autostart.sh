#!/usr/bin/env bash
set -euo pipefail

# Spotify Soloist automatisch starten bij aanmelden op de Raspberry Pi.
# Werkt onder het normale gebruikersaccount (niet met sudo uitvoeren).
if [[ "${EUID}" -eq 0 ]]; then
  echo 'Voer dit script uit als je gewone gebruiker, niet met sudo.'
  exit 1
fi

if [[ ! -x /usr/local/bin/soloist ]]; then
  echo 'Ik vind /usr/local/bin/soloist niet. Controleer eerst: which soloist'
  exit 1
fi

if pgrep -u "$(id -u)" -x soloist >/dev/null 2>&1; then
  echo 'Spotify Soloist draait nog in een terminal.'
  echo 'Stop die eerst met Ctrl+C en voer dit script daarna opnieuw uit.'
  exit 1
fi

config_dir="$HOME/.config/soloist"
key_file="$config_dir/api-key"
launcher="$HOME/.local/bin/start-soloist-ai.sh"
unit_file="$HOME/.config/systemd/user/soloist.service"

mkdir -p "$config_dir" "$HOME/.local/bin" "$HOME/.config/systemd/user" \
         "$HOME/.local/share/soloist" "$HOME/.cache/soloist"
chmod 700 "$config_dir"

if [[ ! -s "$key_file" ]]; then
  echo 'Gebruik de Spotify Soloist API-key uit Spotify for Developers.'
  echo 'De sleutel wordt niet op het scherm getoond.'
  read -r -s -p 'Plak je Spotify Soloist API-key en druk Enter: ' api_key
  echo
  if [[ -z "$api_key" ]]; then
    echo 'Geen sleutel ingevoerd, er is niets geactiveerd.'
    exit 1
  fi
  ( umask 077; printf '%s\n' "$api_key" > "$key_file" )
  unset api_key
fi
chmod 600 "$key_file"

if [[ -f "$unit_file" ]]; then
  echo "Er bestaat al een gebruikersservice op: $unit_file"
  echo 'Om bestaande instellingen niet te overschrijven, is niets gewijzigd.'
  exit 1
fi

cat > "$launcher" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
key_file="$HOME/.config/soloist/api-key"
if [[ ! -s "$key_file" ]]; then
  echo 'Spotify Soloist API-key ontbreekt.' >&2
  exit 1
fi
IFS= read -r key < "$key_file"
if [[ -z "$key" ]]; then
  echo 'Spotify Soloist API-key is leeg.' >&2
  exit 1
fi
exec /usr/local/bin/soloist \
  --device-name 'Mijn AI Robot' \
  --api-key "$key" \
  --data-dir "$HOME/.local/share/soloist" \
  --cache-dir "$HOME/.cache/soloist" \
  --ws 127.0.0.1:0
EOF
chmod 700 "$launcher"

cat > "$unit_file" <<'EOF'
[Unit]
Description=Spotify Soloist - Mijn AI Robot
After=pipewire.service pipewire-pulse.service
Wants=pipewire.service

[Service]
Type=simple
ExecStart=%h/.local/bin/start-soloist-ai.sh
Restart=on-failure
RestartSec=10

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable --now soloist.service

echo
echo 'De automatische Spotify-speler is ingesteld.'
echo 'Controleer met:'
echo '  systemctl --user is-active soloist.service'
echo '  soloist ctl status'
echo 'Bij fouten: journalctl --user -u soloist.service -n 25 --no-pager'
echo
echo 'Je API-key staat uitsluitend in ~/.config/soloist/api-key (alleen voor je account leesbaar).'
