import { useConversation } from "./useConversation";

export function App() {
  const { videoRef, audioRef, state, transcript, endedReason, error, start, end } =
    useConversation();
  const live = state === "connecting" || state === "queued" || state === "connected";

  return (
    <main style={{ fontFamily: "system-ui", maxWidth: 560, margin: "2rem auto" }}>
      <h1>Nuance assistant</h1>
      <video ref={videoRef} autoPlay playsInline width={480} />
      <audio ref={audioRef} autoPlay />
      <p>
        {live ? (
          <button type="button" onClick={() => void end()}>
            Hang up
          </button>
        ) : (
          <button type="button" onClick={() => void start()}>
            Start
          </button>
        )}{" "}
        <small>state: {state}</small>
      </p>
      {error != null && <p role="alert">Couldn't start the conversation.</p>}
      {endedReason && <p>Conversation over: {endedReason}</p>}
      <pre style={{ whiteSpace: "pre-wrap" }}>{transcript}</pre>
    </main>
  );
}
