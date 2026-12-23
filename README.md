# TASSEER AI Support

A context-aware customer support agent for TASSEER, embedded directly in the TASSEER app —
**no ManyChat**. It already knows the authenticated customer, their active transport request,
driver assignment, and latest status before they type a word, and only ever states operational
facts it actually read from TASSEER's live database.

```
TASSEER App (in-app chat)
        │  customer_id (via short-lived support token) + message
        ▼
TASSEER Support API (this repo, FastAPI)
        │
        ├── reads ──► Tasseer MySQL DB (read-only)   ← Source of Truth
        │
        └── calls ──► our own model, Cloudflare Workers AI, or Gemini (language understanding + reply generation)
        │
        ▼
   reply to customer            (or, on escalation)
                                        │
                                        ▼
                              WhatsApp (human handoff, direct Cloud API)
```

## Why no ManyChat

The channel is the TASSEER app itself — a native chat screen calling this API directly — instead
of a third-party chat platform. Escalation to a human still goes out over WhatsApp, but via
Meta's Cloud API directly (`app/integrations/whatsapp.py`), not through ManyChat as an
intermediary.

## Status

Working MVP against the real Tasseer schema. The status/payment/driver-assignment logic in
`app/skills/queries.py` was grounded by reading the actual `api.ksatasseerltdapi.com`
PHP/CodeIgniter model code (not guessed) — see [`TODO_INTEGRATION.md`](TODO_INTEGRATION.md) for
what's confirmed vs. the handful of items that still need a live-DB check or a product decision
before this touches production traffic.

## Layout

```
app/
  core/           config, DB connection (read-only), auth, conversation logging
  integrations/   own model/Cloudflare/Gemini (LLM), WhatsApp Cloud API (human handoff)
  skills/         controlled read functions over the Tasseer DB (support_get_*)
  api/            FastAPI routes (/api/support/chat, /api/support/escalate)
```

The AI never gets raw DB access — it only ever sees the structured `SupportContext` the
`skills` layer resolved, matching the "controlled skills, not unrestricted DB access" design in
the original concept note.

## Running locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # fill in DB (read-only user!), own model, Cloudflare or Gemini key, WhatsApp config
uvicorn app.main:app --reload
```

## Endpoints

- `POST /api/support/chat` — `{"message": "..."}`, `Authorization: Bearer <the app's existing
  session token>` → `{"reply": "...", "escalated": false, "whatsapp_link": null}`
- `POST /api/support/driver/chat` and `/driver/escalate` — same shapes, for the driver app: jobs,
  earnings, wallet, commission due and withdrawals. Only a driver's token works here, and only a
  customer's token works on the two customer endpoints.
- `POST /api/support/escalate` — force a human handoff regardless of what the AI decided,
  returns a WhatsApp deep link prefilled with the order context.

## Deploying

See [`DEPLOY.md`](DEPLOY.md) — two ready paths: Namecheap/cPanel shared hosting (same account as
the main API, via `passenger_wsgi.py`) or Render.com's free tier (via `render.yaml`).

## Roadmap

1. Horse Transport support (this repo's initial focus)
2. Extend the same `skills` pattern to Boarding, Training, Horse Services, Experiences

## Running our own model

Set `SELF_HOSTED_AI_URL` (ending in `/v1`) and `SELF_HOSTED_AI_KEY` and the chat uses our own
open-weight model instead of Cloudflare or Gemini; clear the URL to go back. On the model server:

```bash
llama-server -m model.gguf --alias tasseer -c 4096 -np 1 --host 127.0.0.1 --port 8080 --api-key "$KEY"
```

Put an HTTPS reverse proxy in front (the requests carry customer data) and never open port 8080
itself. Build llama.cpp for that machine (`-DGGML_NATIVE=ON`): a generic build without AVX
answered about five times slower in our tests. If the server is down or takes over 60 s, the user still gets their
real figures plus the WhatsApp link.
