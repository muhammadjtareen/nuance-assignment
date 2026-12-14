# DX notes: where the API/SDK/docs cost the most time

**1. `media-failed` is documented but not in the SDK.**
The JS SDK page and the Errors table say a microphone that fails after connect arrives as an `onChange` event `media-failed` with a `MediaAccessError`. In `@nuancelabs/js-sdk@0.42.2` the string is in neither `index.d.ts` nor `index.js`; comparing against it is a TypeScript error (TS2678). I only found out at build time.
*Fix I'd ship:* add the event, or correct the docs and name the event to use (`mic-silent-changed` / `microphone-changed`).

**2. The voice persona and the backend model are two models, and nothing says how they hand over.**
Observed: the persona speaks first by design (an improvised "wait line"), and holds the backend's result until the user answers any question the persona itself asked. For me that looked like random repeated questions and answers landing on the wrong question. Separately, the backend model invents tool-argument names (I had a `slot` argument and it filled it differently every turn) and, on trick questions, inverted the verdict.
What fixed it: an empty `thinking` append on every `session.delegation.created` (turns the wait line off), no model-chosen argument names (the engine knows the open question), and exact-wording tool results.
*Fix I'd ship:* a documented sequence diagram of persona vs backend turns, a `wait_line: false` option, and strict argument schemas (enum-only, no free names).

**3. The transcript and the backend hear different things.**
`session.input_transcript` gave "I did get there at 1050" and "17 PM" where the backend's own `quote` argument said "seven fifty" and "seven fifty PM". Anything built on the transcript (my live diagram) drew the wrong time. Numbers are the worst case.
*Fix I'd ship:* expose the backend's normalised reading (or a confidence) on the transcript event, or at least document that the two can disagree, and spoken times and numbers should be normalised.
