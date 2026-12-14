import { useEffect, useRef } from "react";
import { Tldraw, createShapeId, toRichText, type Editor, type TLCreateShapePartial, type TLShapeId, type TLShapePartial } from "tldraw";
import "tldraw/tldraw.css";
import type { Card, Entry, Exhibit, Pin } from "./api";
import { buildClaims, toMinutes } from "./Timeline";

/**
 * The detective's whiteboard, drawn with tldraw from the game's own state.
 *
 * The app (listener + engine) decides what is on the board; this file only turns
 * that state into shapes, so the board is instant and never depends on the model
 * remembering to call a tool. Shapes have fixed ids, so each update adds, changes
 * or removes only what differs.
 */

type Color = "green" | "red" | "grey" | "black" | "yellow";
type Desired = { id: TLShapeId; shape: TLCreateShapePartial; sig: string };

const tone = (v?: string): Color => (v === "matches" ? "green" : v === "contradicts" ? "red" : "grey");
const clean = (v?: string | null) => (v ?? "").replace(/^(the|a|an|your|my) /i, "");
const t = (clock?: string | null) => (clock ?? "").replace(/\s*(AM|PM)/i, "");

const EXHIBIT_TARGET: Record<string, [number, number]> = { arrived_at: [310, 120], left_at: [830, 120], where: [570, 130] };

export function buildBoard(card: Card, pins: Pin[], statement: Entry[], answered: Entry[], exhibit: Exhibit | null, exhibitSlot: string | null): Desired[] {
  const out: Desired[] = [];
  const add = (key: string, shape: Record<string, unknown>) => {
    const id = createShapeId(`wb-${key}`);
    out.push({ id, sig: JSON.stringify(shape), shape: { id, ...shape } as TLCreateShapePartial });
  };
  const text = (key: string, x: number, y: number, s: string, color: Color = "black", size: "s" | "m" | "l" = "m") =>
    add(key, { type: "text", x, y, props: { richText: toRichText(s), color, size, font: "draw", autoSize: true } });
  const box = (key: string, x: number, y: number, w: number, h: number, label: string, color: Color, dash: "draw" | "dashed" = "draw") =>
    add(key, { type: "geo", x, y, props: { geo: "rectangle", w, h, dash, color, fill: "none", size: "m", font: "draw", richText: toRichText(label), align: "middle", verticalAlign: "middle" } });
  const ring = (key: string, x: number, y: number, w: number, h: number, color: Color = "red", dash: "draw" | "dashed" = "draw") =>
    add(key, { type: "geo", x, y, props: { geo: "ellipse", w, h, dash, color, fill: "none", size: "m", font: "draw", richText: toRichText("") } });
  const arrow = (key: string, x: number, y: number, dx: number, dy: number, label: string, color: Color, dash: "draw" | "dashed" = "draw") =>
    add(key, { type: "arrow", x, y, props: { start: { x: 0, y: 0 }, end: { x: dx, y: dy }, color, dash, size: "m", font: "draw", arrowheadStart: "none", arrowheadEnd: "arrow", richText: toRichText(label), bend: 0 } });

  const c = buildClaims(pins, statement);
  const where = c["where"], arr = c["arrived_at"], left = c["left_at"], ride = c["transport"], who = c["with_whom"];
  const incident = toMinutes(card.incident_time) ?? 0;
  const aT = arr?.value ? toMinutes(arr.value) : null;
  const lT = left?.value ? toMinutes(left.value) : null;
  const covers = aT !== null && lT !== null ? aT <= incident && incident < lT : null;

  text("title", 0, -100, "WHERE THEY SAY THEY WENT", "grey", "s");
  box("home1", 0, 0, 200, 110, "HOME", "black");
  box("venue", 420, -10, 300, 130, where?.value ? clean(where.value).toUpperCase() : "?", where ? tone(where.verdict) : "grey", where ? "draw" : "dashed");
  box("home2", 940, 0, 200, 110, "HOME", "black");
  arrow("arr1", 210, 55, 200, 0, arr?.value ? `got there ${t(arr.value)}` : "", arr ? tone(arr.verdict) : "grey", arr ? "draw" : "dashed");
  const back = [left?.value ? `left ${t(left.value)}` : "", ride?.value ? `by ${clean(ride.value)}` : ""].filter(Boolean).join(" · ");
  arrow("arr2", 730, 55, 200, 0, back, left || ride ? tone(left?.verdict ?? ride?.verdict) : "grey", left || ride ? "draw" : "dashed");

  // the details, written in the margin
  const notes: [string, string | undefined, string | undefined, string][] = [
    ["with", who?.value ? clean(who.value) : undefined, who?.verdict, "who"],
    ["ate", c["food"]?.value ? clean(c["food"].value) : undefined, c["food"]?.verdict, "food"],
    ["wore", c["clothing"]?.value ? clean(c["clothing"].value) : undefined, c["clothing"]?.verdict, "wear"],
    ["drank", c["drank"]?.value ? clean(c["drank"].value) : undefined, c["drank"]?.verdict, "pay"],
  ];
  notes.filter(([, v]) => v).forEach(([label, v, verdict, key], i) => text(`note-${key}`, 440, 150 + i * 44, `${label}: ${v}`, tone(verdict), "m"));

  // a changed story: the original stays on the board, the new version is marked
  const changed = Object.values(c).filter((x) => x.previous?.length && x.value);
  if (changed.length) text("chg-title", 0, 150, "CHANGED STORY", "red", "s");
  changed.slice(0, 3).forEach((x, i) => {
    const label = card.facts.find((f) => f.id === x.slot)?.label ?? x.slot;
    text(`chg-${x.slot}-old`, 0, 190 + i * 100, `✗ ${label}: ${clean(x.previous![x.previous!.length - 1])}`, "grey", "s");
    text(`chg-${x.slot}-new`, 0, 225 + i * 100, `NEW STATEMENT: ${clean(x.value)}`, "red", "m");
  });

  // where it happened
  if (covers === true) {
    add("x", { type: "geo", x: 660, y: -80, props: { geo: "x-box", w: 70, h: 70, dash: "draw", color: "red", fill: "none", size: "l", font: "draw", richText: toRichText("") } });
    text("x-label", 430, -92, `it happened here, ${t(card.incident_time)}`, "red", "s");
  } else if (covers === false) {
    ring("gone", 900, -25, 280, 160, "red", "dashed");
    text("gone-label", 960, 150, `gone by ${t(card.incident_time)}?`, "red", "s");
  }

  // circle what doesn't add up
  if (where?.verdict === "contradicts") ring("ring-venue", 395, -35, 350, 180);
  if (arr?.verdict === "contradicts") ring("ring-arr1", 225, -5, 170, 120);
  if (left?.verdict === "contradicts") ring("ring-arr2", 745, -5, 170, 120);

  // the record: pinned notes pointing at what they contradict (current exhibit + the last few)
  const shownBefore = answered.filter((e) => (e.kind === "confront" || e.kind === "trap") && e.shown).slice(-2);
  const records: { key: string; slot: string; kind: string; text: string; color: Color }[] = shownBefore.map((e, i) => ({
    key: `ex-old-${i}-${e.slot}`, slot: e.slot, kind: e.kind === "trap" ? "On file" : "Record", text: e.shown ?? "",
    color: e.kind === "trap" ? (e.verdict === "matches" ? "grey" : "red") : e.verdict === "matches" ? "green" : "red",
  }));
  if (exhibit && exhibitSlot) records.push({ key: "ex-now", slot: exhibitSlot, kind: exhibit.kind, text: exhibit.text, color: "yellow" });
  records.slice(-3).forEach((r, i) => {
    const x = i * 400, y = 330;
    add(`${r.key}-card`, { type: "geo", x, y, props: { geo: "rectangle", w: 370, h: 130, dash: "draw", color: r.color, fill: r.color === "yellow" ? "solid" : "none", size: "s", font: "draw", richText: toRichText(`${r.kind.toUpperCase()}\n${r.text}`), align: "middle", verticalAlign: "middle" } });
    const [tx, ty] = EXHIBIT_TARGET[r.slot] ?? [570, 130];
    add(`${r.key}-arrow`, { type: "arrow", x: x + 185, y, props: { start: { x: 0, y: 0 }, end: { x: tx - (x + 185), y: ty - y }, color: "red", dash: "draw", size: "m", font: "draw", arrowheadStart: "none", arrowheadEnd: "arrow", richText: toRichText(""), bend: 0 } });
  });
  return out;
}

/** Add, change or remove only what differs from what is already on the canvas. */
export function applyBoard(editor: Editor, desired: Desired[]) {
  const want = new Map(desired.map((d) => [d.id, d]));
  const have = new Map<TLShapeId, string>();
  for (const id of editor.getCurrentPageShapeIds()) {
    const s = editor.getShape(id);
    if (s && String(id).startsWith("shape:wb-")) have.set(id, String((s.meta as { sig?: string })?.sig ?? ""));
  }
  editor.run(() => {
    const create: TLCreateShapePartial[] = [];
    for (const [id, d] of want) {
      const shape = { ...d.shape, meta: { sig: d.sig } } as TLCreateShapePartial;
      if (!have.has(id)) create.push(shape);
      else if (have.get(id) !== d.sig) editor.updateShape(shape as unknown as TLShapePartial);
    }
    if (create.length) editor.createShapes(create);
    const gone = [...have.keys()].filter((id) => !want.has(id));
    if (gone.length) editor.deleteShapes(gone);
  }, { history: "ignore" });
  editor.zoomToFit({ animation: { duration: 250 } });
}

export default function Whiteboard({ card, pins, statement, answered, exhibit, exhibitSlot }: {
  card: Card; pins: Pin[]; statement: Entry[]; answered: Entry[]; exhibit: Exhibit | null; exhibitSlot: string | null;
}) {
  const editor = useRef<Editor | null>(null);
  const latest = useRef(() => undefined as void);
  latest.current = () => editor.current && applyBoard(editor.current, buildBoard(card, pins, statement, answered, exhibit, exhibitSlot));
  useEffect(() => latest.current());

  return (
    <div className="whiteboard" role="img" aria-label="The detective's whiteboard: a map of where you say you went, with the record pinned beside it">
      <Tldraw
        hideUi
        onMount={(e) => {
          editor.current = e;
          e.updateInstanceState({ isReadonly: true, isGridMode: false });
          e.user.updateUserPreferences({ colorScheme: "light", animationSpeed: 1 });
          latest.current();
        }}
      />
    </div>
  );
}
