import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame } from "remotion";
import { Bubble, Divider, Dramatization, Phone, TEXT_SPEED, phoneThemes } from "./Phone.jsx";

// Dramatized: days later the dinner never happened. Alice gives up, and nobody answers.
export const UNANSWERED_FRAMES = Math.round(70 / TEXT_SPEED);

export const Unanswered = () => {
  const frame = useCurrentFrame() * TEXT_SPEED;
  const theme = phoneThemes.dark;
  const fade = (at) => interpolate(frame, [at, at + 8], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const zoom = interpolate(frame, [0, 70], [1.02, 1.07]);

  return (
    <AbsoluteFill style={{ background: "#000", alignItems: "center", justifyContent: "center" }}>
      <Dramatization />
      <div style={{ transform: `scale(${zoom})` }}>
        <Phone theme={theme} unread={0}>
          <div style={{ position: "absolute", left: 0, right: 0, bottom: 20, display: "flex", flexDirection: "column", gap: 14 }}>
            <Bubble from="Carol" text="where?" theme={theme} style={{ opacity: 0.55 }} />
            <Bubble from="Dave" text="so thursday or friday?" theme={theme} style={{ opacity: 0.55 }} />
            <div style={{ opacity: fade(6), marginTop: 18 }}><Divider day="Saturday" time="11:48 AM" theme={theme} /></div>
            <Bubble from="Alice" text="guess we'll try next week 🙃" theme={theme} style={{ opacity: fade(16) }} />
            <div style={{ textAlign: "right", fontSize: 15, color: theme.meta, padding: "0 20px", marginTop: -8, opacity: fade(30) }}>Delivered</div>
          </div>
        </Phone>
      </div>
    </AbsoluteFill>
  );
};
