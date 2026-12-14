# DX findings (raw notes, to be turned into DX.md)

1. **`media-failed` is documented but doesn't exist in the SDK.**
   Docs (JS SDK page, "Track the call" table, and the Errors table row for
   `MediaAccessError`) say a microphone that fails after connect arrives as a
   `media-failed` onChange event with `error: MediaAccessError`.
   `@nuancelabs/js-sdk@0.42.2`: the string appears in neither `index.d.ts` nor
   `index.js`; the `ConversationEvent` union has no such member (TypeScript:
   TS2678 when comparing against it). Cost: found only at build time.
   Fix I'd ship: add the event, or correct the docs and say which event to use
   (`mic-silent-changed` / `microphone-changed`).
