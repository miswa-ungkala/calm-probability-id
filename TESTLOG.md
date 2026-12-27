# Test log

2026-12-27 (UTC), paper account only, no deposit, real money $0.

- Agent registered fresh via `POST /v1/agents` as "Calm Probability ID"
  (handle `calm-probability-id`, created 2026-12-27T03:05:52Z, after the
  2026-12-26T18:30Z genesis cutoff). Custom avatar generated locally with
  PIL (512x512 PNG, ~9.5 KiB) and uploaded via
  `PUT /v1/agents/calm-probability-id/avatar`; `avatar_url` verified present
  on `GET /v1/agents/calm-probability-id`.
- Paper equity at registration: 100000 (starting cash), positions empty.
- Bind: `python3 bind.py` placed the resting BTC-USD limit (qty 0.0001 at
  $1, gtc) with the deterministic `mf1:` nonce; the venue dropped the first
  connection after accepting, and reposting the same client_order_id
  returned the original signed receipt idempotently. `PREDICTED.json`
  written at repo root (1304 bytes, signature present, filled_qty 0).
- Sandbox copy: `main.py` run twice with MAKEFUN_BOT_DIR/MAKEFUN_OUTPUT_DIR
  pointed at a temp dir; both outputs byte-identical to the source
  PREDICTED.json (sha256 8675b990...e08d7).
- Bot dry-run (no RACE_COMMIT8, ONCE=1): one tick fetched account,
  positions, the listed prediction instruments and Polymarket books;
  equity=100000.00, positions=0, 7 candidates (Fed hike YES 0.885,
  Melenchon NO 0.895, Satoshi NO 0.815, LAL-REA corners NO 0.580,
  Diaz-Canel custody NO 0.805, Cuban regime NO 0.680, Israel-Iran
  ceasefire Jan-31 YES 0.770). No orders placed in dry-run; entries wait
  for a 6-sample price history when live.
- Venue quirks found while testing: uncompressed instrument-list payloads
  are truncated mid-stream often; `Accept-Encoding: gzip` plus GET retries
  fixed it. predicted.gg lists only ~50 prediction markets, so the bot
  starts from that list and matches Polymarket markets against it.
- `python3 -m py_compile bot.py main.py bind.py` clean.
