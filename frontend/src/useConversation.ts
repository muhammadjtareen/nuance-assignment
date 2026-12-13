import { useCallback, useEffect, useRef, useState } from "react";
import { createNuanceConversation } from "@nuancelabs/js-sdk";

type Conversation = ReturnType<typeof createNuanceConversation>;

async function fetchToken(): Promise<string> {
  const response = await fetch("/api/nuance-token", { method: "POST" });
  if (!response.ok) throw new Error(await response.text());
  return ((await response.json()) as { token: string }).token;
}

/**
 * One conversation at a time. We use createNuanceConversation directly (not
 * the SDK's React hook) so handlers are subscribed BEFORE connect(), which the
 * docs say is needed to see the session's first events.
 */
export function useConversation() {
  const videoRef = useRef<HTMLVideoElement>(null);
  const audioRef = useRef<HTMLAudioElement>(null);
  const convRef = useRef<Conversation | null>(null);

  const [state, setState] = useState<string>("idle");
  const [transcript, setTranscript] = useState("");
  const [endedReason, setEndedReason] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);

  const end = useCallback(async () => {
    const c = convRef.current;
    convRef.current = null;
    await c?.disconnect();
  }, []);

  const start = useCallback(async () => {
    await end();
    setError(null);
    setEndedReason(null);
    setTranscript("");

    const c = createNuanceConversation({ token: fetchToken });
    convRef.current = c;

    c.onChange((event) => {
      if (convRef.current !== c) return; // a newer conversation took over
      setState(c.state);
      if (event.type === "tracks-changed") {
        if (videoRef.current) c.avatar.videoTrack?.attach(videoRef.current);
        if (audioRef.current) c.avatar.audioTrack?.attach(audioRef.current);
      }
      // The persona never speaks first: ask it to open once it's in view.
      if (event.type === "avatar-presented") {
        void c.sendInterfaceEvent({
          type: "response.create",
          response: { instructions: "Greet the user and ask how you can help." },
        });
      }
      if (event.type === "session-ended") setEndedReason(event.reason);
    });

    c.onInterfaceEvent((event) => {
      if (convRef.current !== c) return;
      if (event.type === "session.output_transcript.delta") {
        setTranscript((t) => t + String(event.delta));
      }
    });

    try {
      await c.connect();
    } catch (e) {
      setError(e);
      setState(c.state);
    }
  }, [end]);

  // Hang up if the component goes away.
  useEffect(() => () => void end(), [end]);

  return { videoRef, audioRef, state, transcript, endedReason, error, start, end };
}
