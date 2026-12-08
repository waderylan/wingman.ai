import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame } from "remotion";
import { Bubble, Divider, Dramatization, Phone, phoneThemes } from "./Phone.jsx";

// Dramatized: the next day, one last "lmk" and silence.
export const Unanswered = () => {
  const frame = useCurrentFrame();
  const theme = phoneThemes.dark;
  const fade = (at) => interpolate(frame, [at, at + 8], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const zoom = interpolate(frame, [0, 110], [1.02, 1.08]);

  return (
    <AbsoluteFill style={{ background: "#000", alignItems: "center", justifyContent: "center" }}>
      <Dramatization />
      <div style={{ transform: `scale(${zoom})` }}>
        <Phone theme={theme} unread={0}>
          <div style={{ position: "absolute", left: 32, right: 32, bottom: 60, display: "flex", flexDirection: "column", gap: 18 }}>
            <div style={{ opacity: fade(8) }}><Divider text="Tomorrow 4:12 PM" theme={theme} /></div>
            <Bubble from="Alice" text="lmk" theme={theme} style={{ opacity: fade(20) }} />
            <div style={{ textAlign: "right", fontSize: 20, color: theme.meta, opacity: fade(36) }}>Delivered</div>
          </div>
        </Phone>
      </div>
    </AbsoluteFill>
  );
};
