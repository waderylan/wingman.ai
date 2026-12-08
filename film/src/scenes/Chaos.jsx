import React from "react";
import { AbsoluteFill, interpolate, random, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { Bubble, Divider, Dramatization, PHONE, Phone, TEXT_SPEED, phoneThemes } from "./Phone.jsx";
import { phoneFont } from "../theme.js";

// Dramatized: the group text that never lands on a plan. Messages arrive faster and faster.
const thread = [
  [0, "Alice", "dinner this week? who's in"],
  [22, "Bob", "in"],
  [32, "Dave", "in 🙌"],
  [46, "Carol", "maybe"],
  [62, "Alice", "what are we feeling"],
  [76, "Bob", "thai?"],
  [86, "Dave", "had thai monday"],
  [95, "Carol", "pizza"],
  [103, "Bob", "pizza again lol"],
  [110, "Dave", "idk whatever works"],
  [117, "Carol", "you pick"],
  [123, "Bob", "no YOU pick"],
  [129, "Dave", "tacos?"],
  [135, "Carol", "the taco place closed"],
  [141, "Bob", "sushi?? been forever"],
  [150, "Alice", "ok when. friday?"],
  [158, "Bob", "👍"],
  [164, "Dave", "friday works"],
  [180, "divider", "12 min later"],
  [188, "Carol", "wait i can't do friday"],
  [198, "Alice", "thursday??"],
  [205, "Bob", "thursday i'm busy till 6"],
  [211, "Dave", "after 7?"],
  [216, "Carol", "which thursday"],
  [221, "Bob", "is sushi still on"],
  [226, "Dave", "who said sushi"],
  [230, "Carol", "scroll up"],
  [234, "Bob", "i'm not scrolling up"],
  [238, "Dave", "wait so friday?"],
  [242, "Carol", "😭"],
  [246, "Bob", "guys"],
];

const banners = [
  "Dave: ok so thursday?", "Bob: ???", "Carol: did we pick a place", "Dave: who's driving",
  "Bob: guys", "Carol: i said i can't do friday", "Dave: wait", "Bob: sushi sushi sushi",
  "Carol: 🙃", "Dave: can someone just decide", "Bob: is anyone reading this", "Carol: lmk",
  "Dave: thursday works?", "Bob: what time", "Carol: where", "Dave: ??",
  "Bob: hello", "Carol: ok whatever", "Dave: pizza then?", "Bob: NO",
];

const GAP = 14;
const heightOf = ([, from]) => (from === "divider" ? 34 : from === "Alice" ? 66 : 96);
const viewport = PHONE.height - PHONE.head - 40;

export const CHAOS_FRAMES = Math.round(370 / TEXT_SPEED);

export const Chaos = () => {
  const raw = useCurrentFrame();
  const frame = raw * TEXT_SPEED;
  const { fps } = useVideoConfig();
  const theme = phoneThemes.dark;

  const pop = (at) => spring({ frame: frame - at, fps, config: { damping: 11, stiffness: 260 } });
  const shown = thread.filter(([at]) => frame >= at);
  const contentHeight = shown.reduce((sum, m) => sum + (heightOf(m) + GAP) * Math.min(1, pop(m[0])), 0);
  const scroll = Math.max(0, contentHeight - viewport);

  const shake = interpolate(frame, [110, 360], [0, 9], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const dx = (random(`x${raw}`) - 0.5) * shake;
  const dy = (random(`y${raw}`) - 0.5) * shake;
  const zoom = interpolate(frame, [0, 370], [1, 1.1]);
  const unread = shown.filter(([, from]) => from !== "Alice" && from !== "divider").length
    + banners.filter((_, i) => frame >= bannerAt(i)).length * 3;

  return (
    <AbsoluteFill style={{ background: "#000", fontFamily: phoneFont }}>
      <Dramatization />
      {banners.map((text, i) => <Banner key={i} index={i} text={text} frame={frame} fps={fps} />)}
      <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", transform: `translate(${dx}px, ${dy}px) scale(${zoom})` }}>
        <Phone theme={theme} unread={unread}>
          <div style={{ padding: "20px 32px", display: "flex", flexDirection: "column", gap: GAP, transform: `translateY(${-scroll}px)` }}>
            {shown.map(([at, from, text], i) => {
              const p = pop(at);
              const style = { opacity: Math.min(1, p * 1.5), transform: `scale(${0.7 + 0.3 * p})`, transformOrigin: from === "Alice" ? "right bottom" : "left bottom" };
              return from === "divider"
                ? <div key={i} style={style}><Divider text={text} theme={theme} /></div>
                : <Bubble key={i} from={from} text={text} theme={theme} style={style} />;
            })}
          </div>
        </Phone>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};

// Notification banners start once the dates fall apart and keep arriving faster.
const bannerAt = (i) => Math.round(170 + 190 * Math.sqrt(i / banners.length));

const Banner = ({ index, text, frame, fps }) => {
  const at = bannerAt(index);
  if (frame < at) return null;
  const p = spring({ frame: frame - at, fps, config: { damping: 12, stiffness: 240 } });
  const left = index % 2 === 0;
  const x = left ? 60 + random(`bx${index}`) * 300 : 1400 + random(`bx${index}`) * 160;
  const y = 60 + random(`by${index}`) * 880;
  const rot = (random(`br${index}`) - 0.5) * 10;
  return (
    <div style={{
      position: "absolute", left: x, top: y, width: 440, padding: "18px 24px", borderRadius: 26,
      background: "rgb(58 58 62 / 0.92)", color: "#f5f5f7", boxShadow: "0 20px 50px rgb(0 0 0 / 0.5)",
      opacity: Math.min(1, p * 1.4), transform: `translateY(${(1 - p) * -60}px) rotate(${rot}deg) scale(${0.85 + 0.15 * p})`,
    }}>
      <div style={{ fontSize: 19, fontWeight: 700, opacity: 0.75 }}>dinner this week??</div>
      <div style={{ fontSize: 27, marginTop: 4 }}>{text}</div>
    </div>
  );
};
