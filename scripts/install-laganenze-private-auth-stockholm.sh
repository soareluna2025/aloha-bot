#!/usr/bin/env bash
set -Eeuo pipefail

echo "DEZACTIVAT: acest instalator modifică firewall-ul și configurația systemd. Nu îl executa." >&2
echo "Folosește doar scripts/install-stake-settings-safe-stockholm.sh cu SHA-ul exact verificat." >&2
exit 1
