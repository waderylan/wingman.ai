import React from "react";
import { AbsoluteFill, useCurrentFrame } from "remotion";
import { Bubble, Phone, phoneThemes } from "./Phone.jsx";
import { Wordmark, rise } from "../ui.jsx";
import { font, light } from "../theme.js";

// Back in the old thread, now quiet. Then the closing line and the name.
export const Close = () => {
  const frame = useCurrentFrame();
  const theme = phoneThemes.light;
  const hearts = [30, 44, 58].filter((at) => frame >= at).length;
  const threadOut = 1 - rise(frame, 96, 20);
  const line = (at) => rise(frame, at) - rise(frame, 172, 16);

  return (
    <AbsoluteFill style={{ background: light.page, fontFamily: font, color: light.text }}>
      <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", opacity: threadOut, transform: `scale(${1 + 0.04 * rise(frame, 0, 110)})` }}>
        <Phone theme={theme} unread={0}>
          <div style={{ position: "absolute", left: 32, right: 32, bottom: 70, opacity: rise(frame, 4) }}>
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
      <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", gap: 6 }}>
        <div style={{ fontSize: 120, fontWeight: 750, letterSpacing: "-0.045em", opacity: line(112) }}>Less texting.</div>
        <div style={{ fontSize: 120, fontWeight: 750, letterSpacing: "-0.045em", opacity: line(136) }}>More dinner.</div>
      </AbsoluteFill>
      <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", opacity: rise(frame, 186, 30), transform: `scale(${0.96 + 0.04 * rise(frame, 186, 50)})` }}>
        <Wordmark size={104} />
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
