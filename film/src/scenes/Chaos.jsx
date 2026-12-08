import React from "react";
import { AbsoluteFill, interpolate, random, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { Bubble, Divider, Dramatization, LIST_HEIGHT, Notification, Phone, TEXT_SPEED, layout, phoneThemes } from "./Phone.jsx";

// Dramatized: the group text that never lands on a plan. Messages arrive faster and faster.
const thread = [
  [0, "divider", "Today 9:14 PM"],
  [0, "Alice", "dinner this week anyone?"],
  [22, "Bob", "i'm down"],
  [32, "Dave", "same"],
  [46, "Carol", "maybe, depends on the day"],
  [60, "Bob", "where are we thinking"],
  [70, "Dave", "thai?"],
  [79, "Carol", "we just did thai"],
  [87, "Bob", "pizza?"],
  [94, "Dave", "eh"],
  [101, "Alice", "i'm good with anything"],
  [107, "Carol", "same honestly"],
  [113, "Bob", "haven't had sushi in ages"],
  [122, "Alice", "ok what about friday?"],
  [130, "Bob", "works for me"],
  [136, "Dave", "friday's good"],
  [150, "divider", "Today 9:26 PM"],
  [158, "Carol", "wait i can't do friday"],
  [168, "Alice", "thursday?"],
  [175, "Bob", "work till 6 on thursday"],
  [181, "Dave", "i could do after 7"],
  [186, "Carol", "let me check thursday"],
  [190, "Dave", "did we pick a place?"],
  [194, "Bob", "i said sushi"],
  [198, "Carol", "where?"],
  [202, "Dave", "so thursday or friday?"],
];

const banners = [
  "Dave: ok so thursday?", "Bob: ???", "Carol: did we pick a place", "Dave: who's driving",
  "Carol: i said i can't do friday", "Bob: sushi sushi sushi", "Dave: can someone just decide",
  "Bob: is anyone reading this", "Carol: 🙃", "Dave: thursday works?", "Bob: what time", "Carol: where",
  "Dave: ??", "Bob: NO",
];

// Scene length in source frames, before the dramatized-text speed is applied.
const LENGTH = 222;

export const CHAOS_FRAMES = Math.round(LENGTH / TEXT_SPEED);

export const Chaos = () => {
  const raw = useCurrentFrame();
  const frame = raw * TEXT_SPEED;
  const { fps } = useVideoConfig();
  const theme = phoneThemes.dark;

  const pop = (at) => spring({ frame: frame - at, fps, config: { damping: 11, stiffness: 260 } });
  const shown = layout(thread.filter(([at]) => frame >= at));
  const contentHeight = 16 + shown.reduce((sum, m) => sum + (m.height + m.gap) * Math.min(1, pop(m.at)), 0);
  const scroll = Math.max(0, contentHeight - LIST_HEIGHT + 16);

  const shake = interpolate(frame, [170, LENGTH], [0, 9], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const dx = (random(`x${raw}`) - 0.5) * shake;
  const dy = (random(`y${raw}`) - 0.5) * shake;
  const zoom = interpolate(frame, [0, LENGTH], [1, 1.05]);
  const unread = shown.filter((m) => m.from !== "Alice" && m.from !== "divider").length
    + banners.filter((_, i) => frame >= bannerAt(i)).length * 3;

  return (
    <AbsoluteFill style={{ background: "#000" }}>
      <Dramatization />
      {banners.map((text, i) => <Banner key={i} index={i} text={text} frame={frame} fps={fps} />)}
      <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", transform: `translate(${dx}px, ${dy}px) scale(${zoom})` }}>
        <Phone theme={theme} unread={unread}>
          <div style={{ paddingTop: 16, display: "flex", flexDirection: "column", transform: `translateY(${-scroll}px)` }}>
            {shown.map((m, i) => {
              const p = pop(m.at);
              const style = { marginTop: i ? m.gap : 0, opacity: Math.min(1, p * 1.5), transform: `scale(${0.7 + 0.3 * p})`, transformOrigin: m.from === "Alice" ? "right bottom" : "left bottom" };
              if (m.from === "divider") {
                const [day, ...time] = m.text.split(" ");
                return <div key={i} style={style}><Divider day={day} time={time.join(" ")} theme={theme} /></div>;
              }
              return <Bubble key={i} from={m.from} text={m.text} named={m.named} last={m.last} theme={theme} style={style} />;
            })}
          </div>
        </Phone>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};

// Notification banners start once the dates fall apart and keep arriving faster.
const bannerAt = (i) => Math.round(150 + 72 * Math.sqrt(i / banners.length));

const Banner = ({ index, text, frame, fps }) => {
  const at = bannerAt(index);
  if (frame < at) return null;
  const p = spring({ frame: frame - at, fps, config: { damping: 12, stiffness: 240 } });
  const left = index % 2 === 0;
  const x = left ? 90 + random(`bx${index}`) * 300 : 1380 + random(`bx${index}`) * 120;
  const y = 60 + random(`by${index}`) * 880;
  const rot = (random(`br${index}`) - 0.5) * 8;
  return <Notification text={text} style={{
    position: "absolute", left: x, top: y,
    opacity: Math.min(1, p * 1.4), transform: `translateY(${(1 - p) * -60}px) rotate(${rot}deg) scale(${0.85 + 0.15 * p})`,
  }} />;
};
