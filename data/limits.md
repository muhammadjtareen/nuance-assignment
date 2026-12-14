# Nuance Live limits, credits and capacity

Three limits shape every [conversation](/how-a-conversation-works#terminology):

- **Credits.** A conversation spends credits for as long as it runs. You can buy credits, and some plans include an allotment that refreshes.
- **Concurrent conversations.** Your plan caps how many conversations can run at the same time, and how many can start in an hour.
- **Time limit.** Each conversation runs for at most a set length of time.

Your plan sets the numbers, and they can change, so read them from the API rather than writing them into your code.

## Check your limits [#usage]

Your server can read your current limits and what you've used with [get your usage](/reference/api/server/get-your-usage):

```bash
curl https://api.nuancelabs.ai/usage -H "Authorization: Bearer $NUANCE_API_KEY"
```

Its `limits` object holds how many conversations you can run at once, how many you can start in an hour, your daily credits, and how many API keys you can have (`limits.api_keys`).

## Credits [#credits]

A conversation spends credits from the moment the persona starts it until it ends, rounded up to a whole credit per conversation. Getting ready spends nothing, and a conversation that never starts spends nothing. Your plan sets how much time a credit covers.

Credits you buy last until they're spent. Some plans also include an allotment that refreshes on a schedule; it's used first and doesn't carry over.

Once you're out of credits, a new token or conversation is refused with `429` `credits_spent`, and `renews_at` says when your allotment refreshes.

### On the beta plan [#beta-plan]

The beta plan, which every organization starts on, gives you a set number of credits each UTC day. A conversation's credits come from the day it started, and a running conversation's credits so far already count. The day's credits renew at 00:00 UTC and don't carry over. Credits added to your account last until they're spent, and are used once the day's are gone.

## Concurrent conversations [#conversations-at-once]

Your plan sets how many conversations your API keys may have active at once, ones still starting included. A new one past the limit is refused with `409` `concurrency_limit`.

Your server can [list your active conversations](/reference/api/server/list-active-conversations), oldest first, and [end one](/reference/api/server/end-a-conversation) by its id to free a place, such as one whose page closed without ending it. Both take your API key and work only on your organization's conversations.

- A conversation that hasn't started ends at once and spends nothing.
- A running one ends within a few seconds, once the persona leaves, and spends credits until then. It ends as if the user hung up (its `session.closed` may give the reason `error` rather than `close_requested`).
- One that already ended is left as it is.

### Conversations started per hour [#conversations-in-an-hour]

Your plan also sets how many conversations your API keys may start in any hour (`limits.hourly_conversations`). Every conversation created in the last hour counts, whether it ran, ended or never started, except one turned away with `capacity_unavailable`. Past the limit, a start is refused with `429` `start_limit`, and `retry_after_seconds` says when the oldest of the hour's conversations will be an hour old.

Your server can also create only that many session tokens in any hour, counted separately: past it, `POST /session-tokens` answers `429` `start_limit` and creates none. So create a token when the user is about to start, not when the page loads.

## Time limit [#time-limit]

A conversation can run for up to 60 minutes. You can set a shorter limit with `max_session_seconds` in `POST /conversation`; asking for more is refused with `400` `session_too_long`.

On a plan where you buy credits, Nuance sets aside credits for a conversation's whole time limit when it starts, and gives back what it didn't use when it ends. So a conversation starts only if your balance, minus what your running conversations have set aside, covers its time limit. If you leave out `max_session_seconds`, the conversation gets as long as your balance covers, up to the maximum. If your balance can't cover what you asked for, or even a minute, `POST /conversation` returns `429` `credits_spent`.

When the limit is longer than 30 seconds, the persona is told to wrap up about 30 seconds before the end. The `started` event on the events request and `session.expires_at` in `session.started` both say when it ends.
