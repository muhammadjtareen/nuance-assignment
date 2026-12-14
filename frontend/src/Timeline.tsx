import { useMemo } from "react";
import type { Card, Entry, Exhibit, Pin } from "./api";

/** The evening runs 7:00 PM to 10:30 PM. */
const START = 19 * 60;
const END = 22 * 60 + 30;
const W = 640;
const PAD = 26;

type Tone = "ok" | "bad" | "meh" | "live";
const toneOf = (verdict?: string): Tone => (verdict === "matches" ? "ok" : verdict === "contradicts" ? "bad" : "meh");

export function toMinutes(clock: string): number | null {
  const m = /(\d{1,2}):(\d{2})\s*(AM|PM)/i.exec(clock);
  if (!m) return null;
  return ((Number(m[1]) % 12) + (m[3].toUpperCase() === "PM" ? 12 : 0)) * 60 + Number(m[2]);
}
const x = (t: number) => PAD + ((Math.min(END, Math.max(START, t)) - START) / (END - START)) * (W - PAD * 2);
const short = (clock: string) => clock.replace(/\s*(AM|PM)/i, "").replace(/^0/, "");

export type Claim = { slot: string; value: string | null; verdict: string; previous?: string[] };

/** What the player has claimed so far: the live listener's pins, overridden by recorded answers. */
export function buildClaims(pins: Pin[], statement: Entry[]): Record<string, Claim> {
  const map: Record<string, Claim> = {};
  for (const p of pins) map[p.slot] = { slot: p.slot, value: p.value, verdict: p.verdict, previous: p.previous };
  for (const e of statement) if (e.verdict !== "missing") map[e.slot] = { slot: e.slot, value: e.value, verdict: e.verdict, previous: map[e.slot]?.previous };
  return map;
}
type RecordPin = { slot: string; kind: string; text: string; at: number; tone: Tone };

/** Where an exhibit sits on the timeline, if it has a time at all. */
function exhibitTime(slot: string, text: string): number | null {
  if (slot === "where") return 20 * 60; // "…at eight o'clock"
  if (slot === "arrived_at" || slot === "left_at") return toMinutes(text);
  return null;
}

export function Timeline({
  card,
  pins,
  statement,
  exhibit,
  exhibitSlot,
  answered,
}: {
  card: Card;
  pins: Pin[]; // live, while the player is talking
  statement: Entry[]; // after the statement is recorded
  exhibit: Exhibit | null;
  exhibitSlot: string | null;
  answered: Entry[];
}) {
  const incident = toMinutes(card.incident_time) ?? 21 * 60;

  const claims = useMemo(() => buildClaims(pins, statement), [pins, statement]);

  const records = useMemo(() => {
    const out: RecordPin[] = [];
    for (const e of answered) {
      if ((e.kind !== "confront" && e.kind !== "trap") || !e.shown) continue;
      const at = exhibitTime(e.slot, e.shown);
      if (at === null) continue;
      // They rebutted a false claim: grey. They caved or doubled down: red. They recovered: green.
      const tone: Tone = e.kind === "trap" ? (e.verdict === "matches" ? "meh" : "bad") : e.verdict === "matches" ? "ok" : "bad";
      out.push({ slot: e.slot, kind: e.kind === "trap" ? "On file" : "Record", text: e.shown, at, tone });
    }
    if (exhibit && exhibitSlot && exhibit.kind !== "Your own words") {
      const at = exhibitTime(exhibitSlot, exhibit.text);
      if (at !== null) out.push({ slot: exhibitSlot, kind: exhibit.kind, text: exhibit.text, at, tone: "live" });
    }
    return out;
  }, [answered, exhibit, exhibitSlot]);

  const arr = claims["arrived_at"], left = claims["left_at"], where = claims["where"];
  const aT = arr?.value ? toMinutes(arr.value) : null;
  const lT = left?.value ? toMinutes(left.value) : null;
  const barTone: Tone = (arr && arr.verdict === "contradicts") || (left && left.verdict === "contradicts") ? "bad" : arr && left ? "ok" : "meh";
  const covers = aT !== null && lT !== null ? aT <= incident && incident < lT : null;

  const chips = (["with_whom", "food", "clothing", "transport", "drank"] as const)
    .map((slot) => ({ slot, claim: claims[slot] }))
    .filter((c) => c.claim);
  const labelOf = (slot: string) => card.facts.find((f) => f.id === slot)?.label ?? slot;

  const ticks: number[] = [];
  for (let t = START; t <= END; t += 30) ticks.push(t);

  return (
    <div className="timeline" role="img" aria-label="Timeline of your evening, built from what you've said">
      <svg viewBox={`0 0 ${W} 250`} width="100%">
        <text className="tl-lane" x={PAD} y="22">YOUR STORY</text>
        <text className="tl-lane" x={PAD} y="148">THE RECORD</text>

        {ticks.map((t) => (
          <g key={t}>
            <line className="tl-tick" x1={x(t)} x2={x(t)} y1="205" y2="212" />
            <text className="tl-tick-label" x={x(t)} y="226" textAnchor="middle">{`${Math.floor(t / 60) % 12 || 12}:${String(t % 60).padStart(2, "0")}`}</text>
          </g>
        ))}
        <line className="tl-axis" x1={PAD} x2={W - PAD} y1="205" y2="205" />

        {/* the incident */}
        <line className="tl-incident" x1={x(incident)} x2={x(incident)} y1="30" y2="205" />
        <text className="tl-incident-label" x={x(incident)} y="14" textAnchor="middle">{short(card.incident_time)} · it happened</text>
        {covers !== null && (
          <text className={`tl-covers tl-covers--${covers ? "ok" : "bad"}`} x={x(incident)} y="244" textAnchor="middle">
            {covers ? "Your story puts you there" : "Your story has you elsewhere"}
          </text>
        )}

        {/* your presence */}
        {aT !== null && (
          <g key={`bar-${arr.value}-${left?.value}`} className="tl-pop">
            <rect className={`tl-bar tl-bar--${barTone}`} x={x(aT)} y="62" height="26" rx="3" width={Math.max(6, (lT !== null ? x(lT) : x(aT) + 70) - x(aT))} />
            {lT === null && <text className="tl-more" x={x(aT) + 78} y="80">…</text>}
          </g>
        )}
        {aT === null && lT !== null && (
          <g key={`bar-left-${left.value}`} className="tl-pop">
            <rect className={`tl-bar tl-bar--${barTone} tl-bar--open`} x={Math.max(PAD, x(lT) - 70)} y="62" height="26" rx="3" width={Math.min(70, x(lT) - PAD)} />
          </g>
        )}
        {aT !== null && (
          <g key={`a-${arr.value}`} className="tl-pop">
            <line className={`tl-stem tl-stem--${toneOf(arr.verdict)}`} x1={x(aT)} x2={x(aT)} y1="50" y2="88" />
            <text className={`tl-pin tl-pin--${toneOf(arr.verdict)}`} x={x(aT) - 4} y="46" textAnchor="start">Arrived {short(arr.value ?? "")}</text>
          </g>
        )}
        {lT !== null && (
          <g key={`l-${left.value}`} className="tl-pop">
            <line className={`tl-stem tl-stem--${toneOf(left.verdict)}`} x1={x(lT)} x2={x(lT)} y1="50" y2="88" />
            <text className={`tl-pin tl-pin--${toneOf(left.verdict)}`} x={x(lT) + 4} y="46" textAnchor="end">Left {short(left.value ?? "")}</text>
          </g>
        )}
        {where?.value && (
          <g key={`w-${where.value}`} className="tl-pop">
            <circle className={`tl-dot tl-dot--${toneOf(where.verdict)}`} cx={x(20 * 60)} cy="106" r="5" />
            <text className={`tl-pin tl-pin--${toneOf(where.verdict)}`} x={x(20 * 60)} y="126" textAnchor="middle">{where.value.replace(/^the /, "")}</text>
          </g>
        )}

        {/* the record */}
        {records.map((r, i) => {
          const mine = claims[r.slot]?.value ? toMinutes(claims[r.slot].value!) : r.slot === "where" ? 20 * 60 : null;
          const conflict = mine !== null && Math.abs(mine - r.at) > 5;
          return (
            <g key={`${r.slot}-${r.text}-${i}`} className="tl-pop">
              {mine !== null && conflict && <line className="tl-thread" x1={x(mine)} y1="88" x2={x(r.at)} y2="168" />}
              <line className={`tl-stem tl-stem--${r.tone}`} x1={x(r.at)} x2={x(r.at)} y1="160" y2="205" />
              <circle className={`tl-dot tl-dot--${r.tone}`} cx={x(r.at)} cy="160" r="6" />
              <text className={`tl-pin tl-pin--${r.tone}`} x={x(r.at)} y={186 - (i % 2) * 0} textAnchor={x(r.at) > W - 150 ? "end" : "middle"} dx={x(r.at) > W - 150 ? 8 : 0}>
                {r.kind}
              </text>
            </g>
          );
        })}
      </svg>
      {chips.length > 0 && (
        <ul className="tl-chips">
          {chips.map(({ slot, claim }) => (
            <li key={`${slot}-${claim.value}`} className={`chip chip--${toneOf(claim.verdict)} tl-pop`} title={labelOf(slot)}>
              <small>{labelOf(slot).replace(/^(who|what|how) you /, "")}</small>
              {claim.previous?.length ? <del className="was">{claim.previous.join(", ")}</del> : null}
              {claim.previous?.length ? <b className="new-statement">NEW STATEMENT</b> : null} {claim.value ?? "mentioned"}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
