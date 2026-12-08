import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame, useVideoConfig } from "remotion";
import { avatarBg, avatarInk, brandFont, calm, font, light, radius } from "./theme.js";

const clamp = { extrapolateLeft: "clamp", extrapolateRight: "clamp" };
export const rise = (frame, at, length = 24) => interpolate(frame, [at, at + length], [0, 1], { ...clamp, easing: calm });

// The product's wordmark: Josefin Sans, spaced capitals, amber suffix.
export const Wordmark = ({ size, t = light }) => (
  <div style={{ fontFamily: brandFont, fontSize: size, letterSpacing: "0.2em", textTransform: "uppercase", color: t.text, whiteSpace: "nowrap", marginRight: "-0.2em" }}>
    wingman<span style={{ color: t.tail }}>.ai</span>
  </div>
);

export const Avatar = ({ name, size = 64 }) => (
  <div style={{ width: size, height: size, borderRadius: "50%", background: avatarBg(name), color: avatarInk(name), display: "grid", placeItems: "center", fontFamily: font, fontWeight: 700, fontSize: size * 0.42, flex: "none" }}>{name[0]}</div>
);

export const Icon = ({ d, size = 26, color = "currentColor" }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke={color} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ flex: "none" }}>{d}</svg>
);
export const icons = {
  globe: <><circle cx="12" cy="12" r="9" /><path d="M3 12h18M12 3c2.5 2.6 3.8 5.6 3.8 9s-1.3 6.4-3.8 9c-2.5-2.6-3.8-5.6-3.8-9S9.5 5.6 12 3z" /></>,
  lock: <><rect x="5" y="11" width="14" height="10" rx="2" /><path d="M8 11V8a4 4 0 0 1 8 0v3" /></>,
  send: <path d="M5 12h14M13 6l6 6-6 6" />,
  calendar: <><rect x="3" y="5" width="18" height="16" rx="2" /><path d="M3 10h18M8 3v4M16 3v4" /></>,
  list: <path d="M10 6h11M10 12h11M10 18h11M3 6l1.5 1.5L7 5M3 12l1.5 1.5L7 11M3 18l1.5 1.5L7 17" />,
  dollar: <path d="M12 3v18M17 7.5c0-1.9-2.2-3-5-3s-5 1.1-5 3.2c0 4.6 10 2.4 10 7 0 2.1-2.2 3.3-5 3.3s-5-1.2-5-3" />,
};

export const Spinner = ({ frame, size = 26, t = light }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" style={{ transform: `rotate(${frame * 9}deg)`, flex: "none" }}>
    <circle cx="12" cy="12" r="9" fill="none" stroke={t.border} strokeWidth="2.5" />
    <path d="M12 3a9 9 0 0 1 9 9" fill="none" stroke={t.accent} strokeWidth="2.5" strokeLinecap="round" />
  </svg>
);

export const Switch = ({ on, t = light }) => (
  <div style={{ width: 76, height: 44, borderRadius: 22, padding: 4, background: on ? t.accent : t.surface, display: "flex", justifyContent: on ? "flex-end" : "flex-start", flex: "none" }}>
    <div style={{ width: 36, height: 36, borderRadius: "50%", background: "#fff", boxShadow: "0 1px 3px rgb(0 0 0 / 0.25)" }} />
  </div>
);

export const Card = ({ t = light, style, children }) => (
  <div style={{ background: t.bg, color: t.text, borderRadius: radius, boxShadow: t.shadow, border: `1px solid ${t.border}`, fontFamily: font, ...style }}>{children}</div>
);

// A commercial beat: a short bold caption beside an app panel that floats at an angle and drifts toward the camera.
export const Stage = ({ caption, t = light, background, side = "left", children }) => {
  const frame = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();
  const progress = frame / durationInFrames;
  const enter = rise(frame, 0, 26);
  const exit = 1 - rise(frame, durationInFrames - 14, 14);
  const turn = side === "left" ? -1 : 1;
  const panel = {
    transform: `perspective(2400px) rotateY(${turn * interpolate(progress, [0, 1], [16, 7])}deg) rotateX(${interpolate(progress, [0, 1], [7, 3])}deg) scale(${interpolate(progress, [0, 1], [0.94, 1.03])}) translateY(${(1 - enter) * 60}px)`,
  };
  return (
    <AbsoluteFill style={{ background: background ?? t.page, fontFamily: font, color: t.text }}>
      <AbsoluteFill style={{ flexDirection: side === "left" ? "row" : "row-reverse", alignItems: "center", padding: "0 110px", gap: 70, opacity: exit }}>
        <div style={{ width: 560, flex: "none", fontSize: 104, fontWeight: 750, letterSpacing: "-0.045em", lineHeight: 0.98, opacity: enter, transform: `translateY(${(1 - enter) * 30}px)` }}>{caption}</div>
        <div style={{ flex: 1, display: "flex", justifyContent: "center", opacity: enter, ...panel }}>{children}</div>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
