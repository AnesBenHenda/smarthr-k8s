# Mail setup for incident reports (D-49)

The agent can email each finished report: one mail per investigation, subject
`[SmartHR dev] <alertname> <app>: <confidence>`. It uses Gmail SMTP with STARTTLS on
port 587 and a Gmail **app password**, not the account password. Console and file
reports stay on.

You run every command here. Claude never writes to Vault and never sees the values.
The commands read them from your local file `mail_credentials.txt` in the repo root, which
is git-ignored (`.gitignore`). They pass the values over pipes, so nothing is echoed or
stored in shell history.

Keys the agent expects (env names; in the cluster they come from the ESO Secret):

| Key | Value |
|---|---|
| `SMTP_HOST` | `smtp.gmail.com` |
| `SMTP_PORT` | `587` |
| `SMTP_USER` | your Gmail address |
| `SMTP_PASSWORD` | the 16-character app password (spaces are stripped) |
| `MAIL_FROM` | same as `SMTP_USER` (Gmail rewrites other senders) |
| `MAIL_TO` | the recipient; the commands below use your own address |

## 1. Local test mail (`make mail-test`)

Create the git-ignored `incident-agent/mail.local.env` from your file. Run this from the
repo root:

```bash
cd ~/Desktop/intern/smarthr-k8s
E=$(grep '^EMAIL=' mail_credentials.txt | cut -d= -f2- | tr -d '[:space:]')
P=$(grep '^GMAIL-SECRET-AGENT-PASSWORD=' mail_credentials.txt | cut -d= -f2- | tr -d '[:space:]')
( umask 077; printf 'SMTP_HOST=smtp.gmail.com\nSMTP_PORT=587\nSMTP_USER=%s\nSMTP_PASSWORD=%s\nMAIL_FROM=%s\nMAIL_TO=%s\n' \
    "$E" "$P" "$E" "$E" > incident-agent/mail.local.env )
unset E P
git check-ignore -q incident-agent/mail.local.env && echo "ignored by git: OK"

cd incident-agent && make mail-test
```

Expected output: `test mail sent via smtp.gmail.com:587, subject: [SmartHR dev] MailTest incident-agent: high`.
On failure it prints only the exception class:

- `SMTPAuthenticationError`: wrong app password, or 2-Step Verification is off.
- `TimeoutError` or `ConnectionRefusedError`: port 587 is blocked on your network.

## 2. Put the keys in Vault (keeps the OpenRouter key)

`vault kv patch` adds keys and leaves `OPENROUTER_API_KEY` as it is. Vault must be
unsealed. Use the same root token as before, read from `vaultkeys` over stdin:

```bash
cd ~/Desktop/intern/smarthr-k8s
{ grep '^Initial Root Token:' ~/Desktop/intern/vaultkeys | awk '{print $NF}'
  grep '^GMAIL-SECRET-AGENT-PASSWORD=' mail_credentials.txt | cut -d= -f2- | tr -d '[:space:]'; echo
  grep '^EMAIL=' mail_credentials.txt | cut -d= -f2- | tr -d '[:space:]'; echo
} | kubectl -n vault exec -i vault-0 -- sh -c '
  read -r T; read -r P; read -r E
  printf %s "$P" | VAULT_TOKEN="$T" vault kv patch secret/smarthr/agent \
    SMTP_PASSWORD=- SMTP_HOST=smtp.gmail.com SMTP_PORT=587 \
    SMTP_USER="$E" MAIL_FROM="$E" MAIL_TO="$E" >/dev/null && echo "vault: patched"'
```

`SMTP_PASSWORD=-` makes Vault read that one value from stdin. TODO(verify): if your Vault
CLI rejects `-` for `kv patch`, use `SMTP_PASSWORD=@/dev/stdin` instead.

Check that the key **names** are there (values are not printed):

```bash
grep '^Initial Root Token:' ~/Desktop/intern/vaultkeys | awk '{print $NF}' \
  | kubectl -n vault exec -i vault-0 -- sh -c 'read -r T; VAULT_TOKEN="$T" vault kv get -format=json secret/smarthr/agent' \
  | python3 -c 'import json,sys; print(sorted(json.load(sys.stdin)["data"]["data"]))'
# expect: MAIL_FROM, MAIL_TO, OPENROUTER_API_KEY, SMTP_HOST, SMTP_PASSWORD, SMTP_PORT, SMTP_USER
```

**Vault policy: no change needed.** `smarthr-agent-dev` already grants `read` on
`secret/data/smarthr/agent`, the whole secret (README.md, "Vault secret"), so ESO can read
the new keys.

## 3. Turn it on in the cluster (GitOps)

Done by a commit, not by hand. Set `mail.enabled: true` in
`helm/incident-agent/values-dev.yaml` and push. Argo then:

- adds the six keys to the `incident-agent-llm` ExternalSecret;
- adds the env vars to the pod, and the template change restarts it;
- opens egress to TCP 587.

`config.output.email: true` is already set. Without the env the agent logs
`email sink off: missing env ...` (key names only).

Keep `mail.enabled: false` until step 2 is done. ESO fails the whole ExternalSecret,
OpenRouter key included, when a listed key is missing in Vault.

## Behaviour and limits

- A mail failure never fails or delays an investigation. Sending runs in a worker thread
  with 3 attempts (backoff 2 s, 4 s), then the mail is dropped and `agent_mail_failed_total`
  goes up. Logs show only the exception class.
- Caps: 20 mails per UTC day, and one mail per app per 10 minutes: a later same- or lower-tier alert of that app is logged and skipped (report file kept), a higher-tier one gets its own mail (D-52). Skips count as `agent_mail_skipped_total{reason="group"}`.
  Skipped mails are counted in `agent_mail_skipped_total{reason="window|daily_cap|queue_full"}`.
  Delivered mails are counted in `agent_mail_sent_total`.
- Security:
  - Alert labels are untrusted. CR, LF and control characters are stripped from the
    subject, so a label can't inject headers.
  - Subject and body go through the redaction rules again, so emails, JWTs, tokens and DB
    URLs are masked.
- Network: the egress rule allows public IPv4 on TCP 587 only. Private and cluster ranges
  are excluded. `smtp.gmail.com` cannot be pinned to an IP: it resolves to a rotating pool
  of Google addresses across several ranges that change without notice, and NetworkPolicy
  cannot match DNS names. DNS egress already exists (kube-dns only).
- Turn off: set `mail.enabled: false`, or `config.output.email: false`, and push.
