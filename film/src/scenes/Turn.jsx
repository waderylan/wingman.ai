import React from "react";
import { AbsoluteFill, interpolate, interpolateColors, useCurrentFrame } from "remotion";
import { calm, font, light } from "../theme.js";

// The handoff from the dramatized thread to the product: dark and loud becomes light and quiet.
export const Turn = () => {
  const frame = useCurrentFrame();
  const ease = (a, b) => interpolate(frame, [a, b], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: calm });
  const warm = ease(55, 95);
  const line = ease(8, 34);
  const out = 1 - ease(78, 98);

  return (
    <AbsoluteFill style={{ background: interpolateColors(warm, [0, 1], ["#000000", light.page]), alignItems: "center", justifyContent: "center", fontFamily: font }}>
      <div style={{
        fontSize: 96, fontWeight: 750, letterSpacing: "-0.04em",
        color: interpolateColors(warm, [0, 1], ["#f5f5f7", light.text]),
        opacity: line * out, transform: `translateY(${(1 - line) * 24}px)`,
      }}>Let your wingman handle it.</div>
    </AbsoluteFill>
  );
};
