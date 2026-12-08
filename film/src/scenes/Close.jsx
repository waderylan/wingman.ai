import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame } from "remotion";
import { Bubble, Phone, phoneThemes } from "./Phone.jsx";
import { Wordmark } from "./Planning.jsx";
import { app, calm, font } from "../theme.js";

// Back in the old thread, now quiet. Then the closing line and the name.
const clamp = { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: calm };
const rise = (frame, at, length = 24) => interpolate(frame, [at, at + length], [0, 1], clamp);

export const Close = () => {
  const frame = useCurrentFrame();
  const theme = phoneThemes.light;
  const hearts = [40, 56, 72].filter((at) => frame >= at).length;
  const threadOut = 1 - rise(frame, 118, 22);

  return (
    <AbsoluteFill style={{ background: app.page, fontFamily: font, color: app.text }}>
      <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", opacity: threadOut }}>
        <Phone theme={theme} unread={0}>
          <div style={{ position: "absolute", left: 32, right: 32, bottom: 70, opacity: rise(frame, 6) }}>
            <div style={{ position: "relative" }}>
              <Bubble from="Alice" text="thursday 7 at kai ola. see you there" theme={theme} />
              {hearts > 0 && <div style={{
                position: "absolute", right: 8, bottom: -30, padding: "4px 14px", borderRadius: 20, background: "#fff",
                border: `1px solid ${theme.edge}`, fontSize: 24, boxShadow: "0 4px 12px rgb(0 0 0 / 0.08)",
              }}>❤️ {hearts}</div>}
            </div>
          </div>
        </Phone>
      </AbsoluteFill>
      <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", gap: 10 }}>
        <div style={{ fontSize: 104, fontWeight: 750, letterSpacing: "-0.04em", opacity: rise(frame, 140) - rise(frame, 205, 18) }}>Less texting.</div>
        <div style={{ fontSize: 104, fontWeight: 750, letterSpacing: "-0.04em", opacity: rise(frame, 168) - rise(frame, 205, 18) }}>More dinner.</div>
      </AbsoluteFill>
      <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", opacity: rise(frame, 222, 30), transform: `scale(${0.96 + 0.04 * rise(frame, 222, 40)})` }}>
        <Wordmark size={150} />
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
