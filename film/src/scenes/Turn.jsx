import React from "react";
import { AbsoluteFill, interpolateColors, useCurrentFrame } from "remotion";
import { Wordmark, rise } from "../ui.jsx";
import { font, light } from "../theme.js";

// A hard cut from the dark thread to a bright, empty screen; a beat later the logo arrives, then the line.
export const TURN_FRAMES = 120;
const bright = "#fffaf1";

export const Turn = () => {
  const frame = useCurrentFrame();
  const logo = rise(frame, 18, 32);
  const line = rise(frame, 44, 26);
  const out = 1 - rise(frame, 100, 18);

  return (
    <AbsoluteFill style={{ background: interpolateColors(rise(frame, 100, 20), [0, 1], [bright, light.page]), alignItems: "center", justifyContent: "center", gap: 36, fontFamily: font, color: light.text }}>
      <div style={{ opacity: logo * out, transform: `translateY(${(1 - logo) * 20}px) scale(${0.97 + 0.03 * logo})` }}>
        <Wordmark size={120} />
      </div>
      <div style={{ fontSize: 52, fontWeight: 600, letterSpacing: "-0.02em", color: light.muted, opacity: line * out, transform: `translateY(${(1 - line) * 14}px)` }}>
        Let your wingman handle it.
      </div>
    </AbsoluteFill>
  );
};
