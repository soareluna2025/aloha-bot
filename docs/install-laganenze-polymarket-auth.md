# Instalare autorizare Polymarket Laganenze

Ramura: `feat/laganenze-polymarket-auth-only-20261216` (bazată direct pe `release/unified`).
Scope: autentificare MetaMask EIP-712 pentru signer-ul Laganenze, derivare și stocare AES-GCM a acreditărilor CLOB, citiri private read-only pentru sold/ordine/tranzacții. Nu adaugă motor de ordine reale.

## Termius — două comenzi

1. Descarcă și rulează direct scriptul de creare a credentialului din ramura izolată. Salvează cheia de recuperare afișată în password manager și backup offline; cheia protejează acreditările API CLOB criptate pe server. Nu o trimite în chat, Telegram sau GitHub.

```bash
set -o pipefail; cd /home/alohabot/aloha-bot && sudo -u alohabot git -C /home/alohabot/aloha-bot fetch origin feat/laganenze-polymarket-auth-only-20261216:refs/remotes/origin/feat/laganenze-polymarket-auth-only-20261216 && sudo -u alohabot git -C /home/alohabot/aloha-bot show origin/feat/laganenze-polymarket-auth-only-20261216:scripts/setup-polymarket-auth-encryption-key.sh | sudo bash
```

2. După ce ai salvat cheia de recuperare, rulează instalarea:

```bash
set -o pipefail; cd /home/alohabot/aloha-bot && sudo -u alohabot git -C /home/alohabot/aloha-bot show origin/feat/laganenze-polymarket-auth-only-20261216:scripts/install-laganenze-polymarket-auth.sh | sudo bash
```

Scriptul de instalare verifică branch-ul și worktree-ul, face backup SQLite + commit + systemd drop-in, acceptă numai fast-forward, instalează dependențele, repornește `aloha-bot-api.service` și verifică health plus endpoint-ul contului. La eșec încearcă rollback la commitul anterior și restaurează drop-in-ul anterior.

După instalare, butonul **CONECTEAZĂ POLYMARKET CU METAMASK** apare în dashboard. Semnarea este locală în MetaMask. Statusul arată dacă autorizarea și citirile private au reușit.
