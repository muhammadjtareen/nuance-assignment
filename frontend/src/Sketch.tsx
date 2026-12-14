import { useMemo } from "react";
import type { Card, Entry, Pin } from "./api";
import { buildClaims, toMinutes } from "./Timeline";

/** Small seeded generator, so the same drawing wobbles the same way every render. */
function rng(seed: string) {
  let h = 2166136261;
  for (const c of seed) h = Math.imul(h ^ c.charCodeAt(0), 16777619);
  return () => {
    h = Math.imul(h ^ (h >>> 15), 2246822507);
    h = Math.imul(h ^ (h >>> 13), 3266489909);
    return ((h ^= h >>> 16) >>> 0) / 4294967296;
  };
}

/** A box drawn the way a person draws one: corners overshoot, edges wander, two passes. */
function sketchBox(x: number, y: number, w: number, h: number, seed: string): string {
  const r = rng(seed);
  const j = (n = 3) => (r() - 0.5) * n;
  const pass = () =>
    `M${x + j()},${y + j()} L${x + w + j(6)},${y + j()} L${x + w + j()},${y + h + j(6)} L${x + j(6)},${y + h + j()} L${x + j()},${y - 4 + j()}`;
  return `${pass()} ${pass()}`;
}

const tone = (v?: string) => (v === "matches" ? "ok" : v === "contradicts" ? "bad" : "meh");
const clean = (v: string | null | undefined) => (v ?? "").replace(/^(the|a|an|your|my) /i, "");
const t = (clock: string | null | undefined) => (clock ?? "").replace(/\s*(AM|PM)/i, "");

/** What a detective would sketch: where this person went, with arrows, and where it happened. */
export function Sketch({ card, pins, statement }: { card: Card; pins: Pin[]; statement: Entry[] }) {
  const c = useMemo(() => buildClaims(pins, statement), [pins, statement]);
  const where = c["where"], arr = c["arrived_at"], left = c["left_at"], ride = c["transport"], who = c["with_whom"];
  const food = c["food"], wear = c["clothing"], pay = c["drank"];
  const incident = toMinutes(card.incident_time) ?? 0;
  const aT = arr?.value ? toMinutes(arr.value) : null;
  const lT = left?.value ? toMinutes(left.value) : null;
  const covers = aT !== null && lT !== null ? aT <= incident && incident < lT : null;
  const empty = !where && !arr && !left && !ride && !who;

  return (
    <div className="sketch" role="img" aria-label="A hand-drawn map of where you say you went, built from what you've said">
      <svg viewBox="0 0 640 215" width="100%">
        <defs>
          <filter id="rough" x="-5%" y="-5%" width="110%" height="110%">
            <feTurbulence type="fractalNoise" baseFrequency="0.035" numOctaves="2" seed="4" result="n" />
            <feDisplacementMap in="SourceGraphic" in2="n" scale="2.6" />
          </filter>
          <marker id="head" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
            <path d="M1 1 L9 5 L1 9" fill="none" stroke="context-stroke" strokeWidth="1.8" strokeLinecap="round" />
          </marker>
        </defs>
        <text className="sk-title" x="12" y="20">WHERE THEY SAY THEY WENT</text>

        <g filter="url(#rough)">
          {/* home, then the place, then home again */}
          <path className="sk-box" d={sketchBox(18, 70, 100, 56, "home1")} />
          <text className="sk-label" x="68" y="104" textAnchor="middle">HOME</text>

          <path className={`sk-box sk-box--${where ? tone(where.verdict) : "ghost"}`} d={sketchBox(245, 62, 150, 72, `venue-${where?.value ?? "?"}`)} key={`venue-${where?.value ?? "?"}`} />
          <text className={`sk-label sk-ink--${where ? tone(where.verdict) : "ghost"}`} x="320" y="104" textAnchor="middle" key={`vt-${where?.value ?? "?"}`}>
            {where?.value ? clean(where.value).toUpperCase() : "?"}
          </text>

          <path className="sk-box" d={sketchBox(522, 70, 100, 56, "home2")} />
          <text className="sk-label" x="572" y="104" textAnchor="middle">HOME</text>

          {/* arrows */}
          <path className={`sk-arrow sk-draw sk-ink--${arr ? tone(arr.verdict) : "ghost"}`} d="M124 98 C170 90 200 108 240 98" markerEnd="url(#head)" key={`a-${arr?.value}`} />
          <path className={`sk-arrow sk-draw sk-ink--${left || ride ? tone(left?.verdict ?? ride?.verdict) : "ghost"}`} d="M400 98 C450 106 480 90 516 98" markerEnd="url(#head)" key={`l-${left?.value}-${ride?.value}`} />

          {/* who was there */}
          {who && (
            <g className="sk-draw-in" key={`who-${who.value}`}>
              <circle className={`sk-stroke sk-ink--${tone(who.verdict)}`} cx="268" cy="150" r="6" fill="none" />
              <path className={`sk-stroke sk-ink--${tone(who.verdict)}`} d="M268 156 L268 176 M256 164 L280 164 M268 176 L259 192 M268 176 L277 192" fill="none" />
            </g>
          )}

          {/* where it happened */}
          {covers === true && (
            <g className="sk-draw-in">
              <path className="sk-x" d="M356 54 l26 26 M382 54 l-26 26" />
            </g>
          )}
          {covers === false && (
            <g className="sk-draw-in">
              <ellipse className="sk-circle" cx="572" cy="98" rx="62" ry="40" fill="none" />
            </g>
          )}
        </g>

        <g className="sk-notes">
          {arr?.value && <text className={`sk-note sk-ink--${tone(arr.verdict)}`} x="182" y="82" textAnchor="middle">got there {t(arr.value)}</text>}
          {(left?.value || ride?.value) && (
            <text className={`sk-note sk-ink--${tone(left?.verdict ?? ride?.verdict)}`} x="458" y="82" textAnchor="middle">
              {left?.value ? `left ${t(left.value)}` : ""}{ride?.value ? ` · by ${clean(ride.value)}` : ""}
            </text>
          )}
          {who?.value && <text className={`sk-note sk-ink--${tone(who.verdict)}`} x="294" y="170">with {clean(who.value).replace(/^(cousin|neighbour|old friend|sister|colleague|roommate) /i, "")}</text>}
          {covers === true && <text className="sk-note sk-ink--bad" x="392" y="58">it happened here, {t(card.incident_time)}</text>}
          {covers === false && <text className="sk-note sk-ink--bad" x="572" y="156" textAnchor="middle">gone by {t(card.incident_time)}?</text>}
          {[["ate", food], ["wore", wear], ["drank", pay]].map(([label, claim], i) =>
            claim && (claim as { value: string | null }).value ? (
              <text key={label as string} className={`sk-note sk-ink--${tone((claim as { verdict: string }).verdict)}`} x="400" y={150 + i * 18}>
                {label as string}: {clean((claim as { value: string }).value)}
              </text>
            ) : null,
          )}
        </g>
        {Object.values(c).filter((x) => x.previous?.length && x.value).slice(0, 2).map((x, i) => (
          <g key={`chg-${x.slot}-${x.value}`}>
            <text className="sk-note sk-ink--meh" x="12" y={150 + i * 34}>was: {clean(x.previous![x.previous!.length - 1])}</text>
            <text className="sk-note sk-ink--bad" x="12" y={168 + i * 34}>NEW STATEMENT: {clean(x.value)}</text>
          </g>
        ))}
        {empty && <text className="sk-hint" x="320" y="108" textAnchor="middle">The page is blank. Say where you were.</text>}
      </svg>
    </div>
  );
}
