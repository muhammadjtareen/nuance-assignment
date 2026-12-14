# Handling Nuance API errors

Source: Nuance docs (`/errors`, `/troubleshooting`, `/follow`, `/limits`, `/js-sdk`).
Rule from the docs: **branch on `status` + `code`, never on `detail`/`message`**
(`detail` is for developers and can change). Show users our own copy.

There are four places an error can come from. Handle each in its own layer.

| # | Where | How it reaches us | Layer that handles it |
|---|-------|-------------------|-----------------------|
| 1 | `POST /session-tokens` (our server -> Nuance) | HTTP error in `backend/main.py` | Backend: normalise, forward a small JSON shape |
| 2 | `POST /conversation` (browser -> Nuance, inside `connect()`) | SDK throws a typed error | Frontend: `instanceof` checks |
| 3 | During the call | `error` / `session.closed` events, SDK `onChange` events | Frontend |
| 4 | Our own infra (DB, Render cold start, our rate limit) | Our routes | Backend + frontend |

## 1. Creating a token (backend)

The browser never sees Nuance's response, only ours. So the backend must translate
and keep the useful fields: `code`, `retry_after_seconds`, `renews_at`.
Planned response shape for any failure of `/api/nuance-token`:
`{ "code": "<ours or Nuance's>", "retry_after_seconds": 30 | null, "message": "<safe text>" }`.

| Status / code | Meaning | Retry? | What we do |
|---|---|---|---|
| 429 `credits_spent` | Credits used up; `renews_at` says when | No, until renewal | "We've hit today's limit, back at <renews_at>." Do not retry. |
| 429 `start_limit` | Too many tokens this hour | After `retry_after_seconds` | "Busy right now" + countdown |
| 403 `organization_paused` / `organization_suspended` | Account problem | No | Generic "unavailable"; **alert the owner** (support@nuancelabs.ai) |
| 401 `not_authenticated`, 401 `api_key_revoked` | Our API key is wrong/revoked | No | Log loudly, generic message. This is our bug. |
| 403 `api_key_required` / `api_key_in_browser` | Key used the wrong way | No | Our bug; log |
| 400 `unknown_persona`, `reserved_persona`, `prompt_too_long`, `unknown_interface` | Bad config we sent | No | Our bug; log; fix config |
| 400 `app_review_refused` / `instructions_refused` | Prompt or tools refused. `app_review_refused` can count toward pausing the org. | No | Check the prompt; never retry in a loop. These have `error.code`, not a top-level `code`. |
| 400 `app_review_held` | Daily review quota used; review finishes within a day | Later | Only for a *new* prompt/tools combo. Avoid changing prompts in production. |
| 422 `interface_setup` (or other 422) | We sent an invalid setup | No | Our bug; `detail` says where |
| 5xx / network error / timeout | Nuance down | Yes, short backoff | 502 to the client with a retryable flag |

Notes:
- The first token for a *new* prompt+tools combination is slower (review, a few seconds).
- `end_user_id`: letters, digits, `_ . : -`, max 128 chars, never an email/name.
- A created token can still carry `warnings` (tools dropped). Log them in dev.
- Token must be used within 60 s; it is single-conversation. Mint it when the user presses Start, not on page load.

## 2. Starting the conversation (frontend, `connect()` rejects)

Use `instanceof`, then fields. Never read `message`.

| SDK error | Fields | Meaning | User-facing action |
|---|---|---|---|
| `ApiError` 429 `capacity_unavailable` | `retryAfterSeconds` | No capacity right now; nothing spent | "Busy, try again" + countdown; same token works if <60 s old |
| `ApiError` 503 `busy` | `retryAfterSeconds` (default 3) | Too many starts at once | SDK already retries; then offer Retry |
| `ApiError` 503 `unavailable` / `maintenance` | | Try again shortly / maintenance notice (safe to show `detail`) | Retry button |
| `ApiError` 409 `concurrency_limit` | `active`, `limit` | Too many live conversations (stale ones count) | Server can list + end old conversations; ask user to retry |
| `ApiError` 429 `start_limit` / `credits_spent` | `retryAfterSeconds`, `renewsAt` | Plan limits | As above |
| `ApiError` 401 `not_authenticated` | | Token expired/used | Mint a fresh token and retry once |
| `ApiError` 403 `legal_blocked` | | Region not offered | Say it's unavailable here; **don't retry** |
| `ApiError` 403 `legal_required` | | Account hasn't accepted terms / failed age check | Our config problem; log |
| `ApiError` 403 `policy_curfew` / `PolicyCurfewError` | `retryAfterSeconds` | This user is paused for repeated violations | Show the wait; don't retry |
| `MediaAccessError` | `device`, `reason` | Mic (or camera) couldn't be opened | Explain how to allow it; offer "continue without camera" |
| `WebRTCUnavailableError` | | WebRTC disabled | Ask to enable or switch browser |
| `JoinTimeoutError` | | No connection in 60 s, usually VPN/extension | "Turn off VPN / privacy extension and retry" |
| `MaintenanceError` | `message` | Safe to show as-is | Show it |
| `ActiveSessionError` | | Too many at once | Retry later |

Also: persona takes up to ~30 s to get ready. Show a "getting ready" state; if the user
cancels, call `disconnect()` so the slot is freed (otherwise it counts against concurrency).

## 3. During the call

SDK `onChange` events: `join-slow` (10 s, say "still trying", VPN hint), `link-poor`
(offer to end), `network-changed` (`good/poor/lost`), `mic-silent-changed`,
`media-failed` (mic died mid-call: tell user, offer `user.unmuteAudio()` or end),
`session-ended` (`reason`).

Interface `error` events: most leave the call running. These **end** it:
`output_not_ready` (video didn't start in 5 s), `llm_unavailable`/`llm_rejected`/`llm_failed`
as `server_error` after ~30 s without a reply, `session_closed`, or an `error` instead of
`session.started`. After any of these: mint a new token and let the user start again.

`session.closed` `reason`: `close_requested` (user), `expired` (time limit), `end_call`
(persona said goodbye), `error` (failed, restart), `connection_lost`, `content` and
`age_check` (safety; **show the event's `message` verbatim**, don't offer instant retry).

Stuck detection (from Troubleshooting): no `session.started` ~30 s after connect -> hang
up and restart; ~15 s after the user's first words with no reply/transcript/tool call ->
hang up and restart. A call waiting on *our* tool is not stuck.

Tool failures arrive as `response.failed` with `response.error.code`:
retryable `backend_unreachable`, `backend_unavailable`, `backend_capacity`; maybe
`backend_error`, `server_error`; do not retry `backend_refused`. Others (`no_answer`,
`call_as_text`, `voice_turn`, `too_many_steps`, `deadline`, `abandoned`) just surface as the
persona saying it couldn't finish. Tool results must be checked: arguments come from the model.

## 4. Our own failure modes

- Render free instance asleep: first request is slow -> "waking up" state, retry.
- Database down: voice must keep working; DB features degrade (`/api/health/db` 503).
- Our rate limit hit: 429 with `retry_after_seconds`, same shape as above.
- Troubleshooting items that are not errors: no sound = start from a click and attach the
  audio element; persona never speaks first = send `response.create` on `avatar-presented`;
  persona echoes itself = speakers too loud, suggest headphones.

## Status in this repo

Implemented: token route passes Nuance's status and body through (raw).
**Not yet:** normalised error shape, frontend `instanceof` handling and user copy, stuck
detection, rate limiting, client error reporting. Today the page shows one generic message.
