# Glossary

Terms used in code, issues and docs for the Smart Legal Advisory backend.

- **Chat turn**: one question and its answer in a conversation. `app/chat/service.run_turn` is the only
  way to make one; both the HTTP route and the WebSocket call it. Saved in one commit or not at all.
- **Free allowance**: the free plan's question budget (`FREE_QUERY_LIMIT` per window). A question is
  *reserved* before the pipeline runs and *released* if no answer is delivered. Paid plans skip it.
- **One-time code**: a 6-digit code emailed for a *purpose*: `verify_email` (sign up), `reset_password`,
  `change_email`, `delete_account`. Stored only as a keyed hash; 5 attempts, 15 minutes, newest code only
  (`app/auth/codes.py`).
- **Session**: what a login creates: an access token plus a refresh token in one *family*. Refreshing
  rotates the refresh token; reusing an old one ends the family. *Ending all sessions* bumps the
  user's `token_version`.
- **Pipeline**: the AI/RAG answering service behind `app/chat/pipeline_client.get_pipeline()`.
  Simulated until the AI/ML team's pipeline is connected.
- **Mailer**: where email goes (`app/common/email_client.get_mailer()`): Brevo, SMTP, or the console
  (development only prints codes).
- **Demo checkout**: `POST /billing/checkout` activating a plan without payment; only with
  `BILLING_DEMO_MODE=true`.
- **Legal source** (RAG document): a statute/act/ordinance/regulation an admin submits for the
  knowledge base; its row id is the ingestion job id.
