# Security

This is a personal trading bot. A leaked broker or LLM key can cost real
money, so secrets are handled as follows.

## Where secrets live

- **Never in the repository.** `.env`, `*.pem`, `*private_key*`,
  `tiger_openapi_config.properties` and `secrets/` are gitignored.
  `.env.example` contains placeholder names only.
- Environment variables, loaded from a local `.env` file or the shell:
  `OPENAI_API_KEY` / `XAI_API_KEY` (LLM), `TIGER_ID`, `TIGER_PAPER_ACCOUNT`, `TIGER_LIVE_ACCOUNT`
  (loaded as pydantic `SecretStr`, so they never appear in repr or logs).
- The Tiger private key stays in a file **outside the repo**. Only its path is
  configured (`TIGER_PRIVATE_KEY_PATH`). Restrict the file to your user
  account.
- Code must never print, log or put secrets in exception messages. Account
  numbers are masked to the last 4 digits in logs.
- Pre-commit (`gitleaks`, `detect-private-key`) and CI (`gitleaks`) scan for
  leaked secrets. Install the hooks with `pre-commit install`.

## If a key leaks

Treat any key that was committed, pasted into a chat or issue, or logged as
leaked, even if the commit was later removed.

### Tiger OpenAPI
1. Sign in to Tiger's official developer portal or app and **disable or
   regenerate the OpenAPI key pair** for the account. Follow Tiger's current
   documentation; the exact menu names change.
2. Check recent orders, positions and fund transfers in the Tiger app for
   anything you did not do. Contact Tiger support if anything looks wrong.
3. Put the new private key file outside the repo and update
   `TIGER_PRIVATE_KEY_PATH`.
4. Keep `LIVE_TRADING=false` until you have confirmed the account is clean.

### LLM provider (OpenAI or xAI)
1. Revoke the key in the provider's dashboard and create a new one.
2. Check the provider's usage page for unexpected spend, and set a spend limit.
3. Update `.env` locally.

### After any leak
- Remove the secret from git history (for example with `git filter-repo`),
  force-push only after coordinating, and rotate the key anyway, because
  history rewrites do not remove clones or caches.
- Record what happened and the fix in a short note under `docs/`.

## Reporting

This is a single-owner project. Report security problems to the repository
owner directly, not in a public issue.
