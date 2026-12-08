import React from "react";
import { AbsoluteFill, interpolate, interpolateColors, useCurrentFrame } from "remotion";
import { app, calm, font } from "../theme.js";

// The handoff from the dramatized thread to the product: dark and loud becomes light and quiet.
export const Turn = () => {
  const frame = useCurrentFrame();
  const warm = interpolate(frame, [70, 115], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: calm });
  const line = interpolate(frame, [12, 40], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: calm });
  const out = interpolate(frame, [95, 118], [1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });

  return (
    <AbsoluteFill style={{
      background: interpolateColors(warm, [0, 1], ["#000000", app.page]),
      alignItems: "center", justifyContent: "center", fontFamily: font,
    }}>
      <div style={{
        fontSize: 92, fontWeight: 700, letterSpacing: "-0.035em",
        color: interpolateColors(warm, [0, 1], ["#f5f5f7", app.text]),
        opacity: line * out, transform: `translateY(${(1 - line) * 24}px)`,
      }}>Let your wingman handle it.</div>
    </AbsoluteFill>
  );
};
