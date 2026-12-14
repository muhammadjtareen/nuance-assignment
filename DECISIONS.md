https://nuance-assignment.onrender.com
Passcode: none

# The Perfect Alibi: a face-to-face interrogation game

**What it is.** You are the suspect. Detective Mira (Nuance persona `mira`, shown as an AI character) interviews you out loud about a made-up evening you had 30 seconds to learn. She leads, nitpicks vague answers, reads your own words back, puts records in front of you (some true, some bluffs) and reacts to what you do: camera off, looking away, walking out. A live board (whiteboard map, timeline, suspicion gauge, composure trace, your camera on a security monitor) fills in as you talk. She stops asking at 3:45 and cuts in at 4:40 ("I have another meeting") so the goodbye lands before 5:00. You get CLEARED (85+) or CHARGED, a scorecard (including how compelling your story was) and your story set against the record. A working microphone is required; no camera is an in-character red flag, not a penalty.
**Why a face and a voice.** The game is pressure: her pauses, being cut off, a stare while you hesitate, "I notice you looked away". The voice timing is also the measurement (how long before you answer, ums, restarts). On a text screen you could think for ten seconds.

**API parts used.** Persona and video; delegation with one tool (`log_answer`); `response.create` for her opening and verdict; `thinking` and `commentary` appends (her manner, memory of what you said, reactions); `session.output_audio.interrupt` and `input_audio.mute` for the cutoff; transcript deltas and `speaking-changed` (live pins, hesitation timing); avatar and microphone audio tracks (waveforms, the lamp); the camera track.

**Shared state, both ways.** The engine decides her next line and sends it as the tool result with what has been established; her reading of your answer (`log_answer`) moves the board, the gauge and the score. A deterministic listener cross-checks her.

**Deploy and rollback.** One Docker service on Render, defined in `render.yaml`; `NUANCE_API_KEY` is a host secret; the browser only gets a short-lived session token. Pushing to `main` deploys; the footer shows the commit. Roll back from the Render dashboard (Events, Rollback, about a minute) or `git revert <hash> && git push`.

## Three decisions and what each cost
1. **The engine writes her words; she speaks them.** She is two models (voice and backend) and improvised her own questions. Exact-wording tool results fixed it. Cost: less improvisation, a short reaction before each line, and 2-6 seconds between your answer and her next line.
2. **Scoring is rule-based, not a model's opinion.** Small fixed fact pools and a deterministic listener. Cost: limited vocabulary, and speech-to-text garbles numbers ("seven fifty" became "1050"), so the board trusts her clean quote over the transcript.
3. **No database; games live in memory.** I built Postgres/RAG first and removed it. Cost: a restart ends games in progress, and it runs on one instance.

**Deliberately not done:** accounts or history, a second persona, measured face or gaze (her "I notice" remarks are unscored, not proof).
**One more week:** make the engine a scene runner (beats, objectives, cues from a script file) and the persona a rehearsal partner for an actor: she cues lines, reacts, holds dramatic silences, and measures pickup timing, with a second persona on a second conversation for a full ensemble. Also: a summariser (a model call on my server, or the post-call transcript) that lifts the 2,000-character limit on what I can pass her mid-call, so she remembers everything the guest said and everything she said; on-device face landmarks; saved scores; and replacing the remaining timers with API events.
**Rough edges:** a few timers still sit beside the API events (cutoff, prods, a retry on the verdict); the free host sleeps when idle.

**One real mistake and the check that caught it.** My scoring charged someone who told the truth: the backend model inverted verdicts on false claims and the listener trusted garbled transcripts. I found it reading the per-game trace (`logs/*.jsonl`), then replayed that real game as a regression test (72 CHARGED became 89 CLEARED). Later logs showed the diagram drawing the wrong time, which led to the quote-over-transcript fix.

**Time.** About an hour of setup came before the clock (hello page, Quickstart, a Postgres/RAG experiment, visible in the git history before 8:57 PM), then roughly 5.5 hours on the build. An AI coding agent did most of the typing; see TRANSCRIPT.md.
