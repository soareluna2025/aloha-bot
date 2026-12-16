# Instalare autorizare Polymarket Laganenze

Ramura: `feat/laganenze-polymarket-auth-only-20261216` (bazată direct pe `release/unified`).
Scope: autentificare MetaMask EIP-712 pentru signer-ul Laganenze, derivare și stocare AES-GCM a acreditărilor CLOB, citiri private read-only pentru sold/ordine/tranzacții. Nu adaugă motor de ordine reale.

## Termius — două comenzi

1. Creează credentialul criptat și salvează cheia de recuperare afișată în password manager + backup offline. Această cheie recuperează fișierul local criptat cu acreditările API CLOB; nu o trimite în chat, Telegram sau GitHub. Dacă o pierzi, acreditările locale nu mai pot fi decriptate și va trebui repetată autorizarea MetaMask.

```bash
cd /home/alohabot/aloha-bot && sudo bash scripts/setup-polymarket-auth-encryption-key.sh
```

2. După ce ai salvat cheia de recuperare:

```bash
cd /home/alohabot/aloha-bot && sudo bash scripts/install-laganenze-polymarket-auth.sh
```

Scriptul de instalare verifică branch-ul și worktree-ul, face backup SQLite + commit + systemd drop-in, acceptă numai fast-forward, instalează dependențele, repornește `aloha-bot-api.service` și verifică health plus endpoint-ul contului. La eșec încearcă rollback la commitul anterior și restaurează drop-in-ul anterior.

După instalare, butonul **CONECTEAZĂ POLYMARKET CU METAMASK** apare în dashboard. Semnarea este locală în MetaMask. Statusul arată dacă autorizarea și citirile private au reușit.
