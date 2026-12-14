https://nuance-assignment.onrender.com
Passcode: none (demo.mp4 is included)

# The Perfect Alibi: a face-to-face interrogation game

**What it is.** You are the suspect. Detective Mira (Nuance persona `mira`, an AI character, shown as one) interviews you out loud about a made-up evening you had 30 seconds to learn: eight facts and a silly incident (a stolen pumpkin, a vanished stapler). She leads, quotes you back to yourself, puts records in front of you (some true, some bluffs), and calls out how you speak. A live board (hand-drawn whiteboard map, timeline, suspicion gauge, composure trace, your own camera on a security monitor) fills in as you talk. She nitpicks vague answers, reads your own words back, and reacts to what you do (camera off, looking away, walking out). The five minutes are planned: she stops asking at 3:45 and cuts in at 4:40 ("I have another meeting") so the goodbye lands before 5:00. At the end: CLEARED (85+) or CHARGED, a scorecard (including how compelling your story was) and your story set against the record. A working microphone is required; a missing camera is an in-character red flag, not a penalty.
**Why it needs a face and a voice.** The game is pressure: her pauses, being cut off, a stare while you hesitate, "I notice you looked away". On a text screen you can think for ten seconds; with a person watching you cannot. Voice timing is also the measurement (how long before you answer, ums, restarts).

**API parts it leans on.** Persona + video avatar; the delegation model with one tool (`log_answer`); `response.create` for her opening and verdict; `thinking` appends (her manner, camera off, and an empty one to silence the "wait line"); transcript deltas and `speaking-changed` (live pins, hesitation timing); avatar and microphone audio tracks (waveforms, the lamp); the user's camera track (suspect feed).

**Shared state, both ways.** The page and engine decide what she says next (the tool result carries her exact next line plus what has been established); her reading of your answer (`log_answer`) changes the board, the gauge and the score. A deterministic listener cross-checks her.

**Deployed.** One Docker service on Render (FastAPI serves the built React app). `NUANCE_API_KEY` is a Render secret; the browser only gets a short-lived session token. Footer shows the commit. Auto-deploys on push to `main`. **Rollback:** Render dashboard, Events, "Rollback" to the previous deploy (about a minute), or `git revert <hash> && git push`.

## Three decisions and what each cost
1. **The engine writes her words; she speaks them.** She has two models (voice persona + backend) and improvised her own questions and answered the wrong question. Exact-wording results fixed that. Cost: less natural improvisation, a short reaction ("Hm.") then the line, and 2-6 seconds between your answer and her next line.
2. **Scoring is deterministic, not a model's opinion.** Facts are small fixed pools, a rule-based listener reads times, places and yes/no. Cost: the vocabulary is limited, and speech-to-text garbles numbers ("seven fifty" became "1050"), which I patched by trusting her clean quote over the transcript for the diagram.
3. **No database, in-memory games.** I built Postgres/RAG first and removed it: a stateless, one-service game is easier to run, roll back and reason about. Cost: a restart or redeploy ends games in progress, and there is only one instance.

**Rough edges, honestly:** the page still uses a few timers (cutoff, prods, a retry on the verdict) next to the API events; speech-to-text can garble numbers; a restart ends games in progress; the free host sleeps when idle.

**Deliberately not done:** history or accounts, a second persona, face or gaze measurement (her "I notice" remarks are unscored and not proof), and per-IP rate limiting.

**One more week:** good cop / bad cop as two personas on two simultaneous conversations; on-device face landmarks so her remarks are measured; a daily shared case; persisted scores.

**One real mistake and the check that caught it.** My scoring charged a player who told the truth: the backend model inverted verdicts on false claims, and the listener trusted garbled transcripts. I found it by reading the per-game trace (`logs/*.jsonl`, every event in order), then replayed that real game as a regression test (72 CHARGED became 89 CLEARED). Later the same logs showed the diagram drawing the wrong time, which led to the quote-over-transcript fix.

**Honest notes.** About an hour of setup came before the clock started (a hello page, the Quickstart, the Postgres/RAG experiment, visible in the git history before 8:57 PM). Roughly 6 hours on the build itself. I used an AI coding agent heavily; see TRANSCRIPT.md.
