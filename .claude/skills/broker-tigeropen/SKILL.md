---
name: broker-tigeropen
description: Use when writing or changing code that calls the tigeropen SDK or Tiger OpenAPI (market data, account, positions, orders, push/streaming), or when reviewing TODO(verify tigeropen) items.
---

# Tiger OpenAPI rules

- Never invent methods, parameters or return fields. Verify against the
  installed tigeropen package source (inspect it in site-packages) and the
  official documentation. If you cannot verify, leave
  `# TODO(verify tigeropen): <what is unknown>` and make the code path raise
  NotImplementedError behind a safe guard.
- All tigeropen imports live ONLY in trading_bot/data/tiger_*.py and the
  Tiger broker module in trading_bot/execution/ (today `tiger.py`; the
  kickoff names it `tiger_broker.py`), behind the DataSource and
  BrokerInterface interfaces. Nothing else imports tigeropen.
- Credentials: load the config/private key from a path given by an
  environment variable, outside the repo. Never print or log config objects.
- Paper and live account ids are separate config values. At startup, query
  the account and assert its type matches the requested mode.
- Respect rate limits: cache where sensible, back off on errors, bounded
  retries, explicit timeouts.
- Fractional orders, settlement/same-day reuse of proceeds, shortability and
  day-trading limits must be verified, not assumed. Keep them as config flags
  until verified.
- Unit tests mock tigeropen. An optional integration test suite is marked
  `@pytest.mark.tiger_paper`, skipped unless TIGER_PAPER_TESTS=1, and is
  READ-ONLY (no order placement).
- Do not add new market-data subscriptions or paid features without telling
  the human (API market data is billed separately from the app).
