import React from "react";
import { AbsoluteFill, interpolate, interpolateColors, useCurrentFrame } from "remotion";
import { app, avatarBg, avatarInk, calm, font } from "../theme.js";

// The same dinner in wingman.ai, redrawn from the app's screens. Calm pacing, one thing at a time.
const clamp = { extrapolateLeft: "clamp", extrapolateRight: "clamp" };
const ease = (frame, from, to, length = 24) => interpolate(frame, [from, from + length], [0, 1], { ...clamp, easing: calm }) - interpolate(frame, [to, to + length], [0, 1], { ...clamp, easing: calm });
const rise = (frame, at, length = 24) => interpolate(frame, [at, at + length], [0, 1], { ...clamp, easing: calm });

const BEATS = { compose: [0, 160], checks: [170, 390], search: [400, 550], plan: [560, 900] };

export const Planning = () => {
  const frame = useCurrentFrame();
  const agreed = rise(frame, 760, 30);
  return (
    <AbsoluteFill style={{ background: interpolateColors(agreed, [0, 1], [app.page, "#f8e3da"]), fontFamily: font, color: app.text }}>
      <TopNav />
      {Object.entries(BEATS).map(([name, [from, to]]) => {
        const Beat = { compose: Compose, checks: Checks, search: Search, plan: PlanCard }[name];
        const local = frame - from;
        if (local < 0 || frame > to + 24) return null;
        return <AbsoluteFill key={name} style={{ top: 96, opacity: ease(frame, from, to), alignItems: "center", justifyContent: "center" }}>
          <Beat frame={local} agreed={agreed} />
        </AbsoluteFill>;
      })}
    </AbsoluteFill>
  );
};

const TopNav = () => (
  <div style={{ height: 96, display: "flex", alignItems: "center", padding: "0 56px", borderBottom: `1px solid ${app.border}`, background: app.bg }}>
    <Wordmark size={34} />
  </div>
);

export const Wordmark = ({ size }) => (
  <div style={{ fontFamily: font, fontSize: size, fontWeight: 750, letterSpacing: "-0.035em", color: app.text }}>
    wingman<span style={{ color: app.accent }}>.ai</span>
  </div>
);

const Avatar = ({ name, size = 64 }) => (
  <div style={{ width: size, height: size, borderRadius: "50%", background: avatarBg(name), color: avatarInk(name), display: "grid", placeItems: "center", fontWeight: 700, fontSize: size * 0.42, flex: "none" }}>{name[0]}</div>
);

const Icon = ({ d, size = 26, color = "currentColor" }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke={color} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">{d}</svg>
);
const globe = <><circle cx="12" cy="12" r="9" /><path d="M3 12h18M12 3c2.5 2.6 3.8 5.6 3.8 9s-1.3 6.4-3.8 9c-2.5-2.6-3.8-5.6-3.8-9S9.5 5.6 12 3z" /></>;
const lock = <><rect x="5" y="11" width="14" height="10" rx="2" /><path d="M8 11V8a4 4 0 0 1 8 0v3" /></>;
const send = <path d="M5 12h14M13 6l6 6-6 6" />;

const Spinner = ({ frame, size = 26 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" style={{ transform: `rotate(${frame * 9}deg)` }}>
    <circle cx="12" cy="12" r="9" fill="none" stroke={app.border} strokeWidth="2.5" />
    <path d="M12 3a9 9 0 0 1 9 9" fill="none" stroke={app.accent} strokeWidth="2.5" strokeLinecap="round" />
  </svg>
);

// Beat 1: Alice describes the dinner once and turns on web search.
const request = "Dinner with Bob, Carol and Dave this week";
const Compose = ({ frame }) => {
  const typed = request.slice(0, Math.max(0, Math.floor((frame - 20) / 1.8)));
  const searchOn = frame >= 110;
  const sent = rise(frame, 135, 12);
  return (
    <div style={{ width: 1240, display: "flex", flexDirection: "column", gap: 40 }}>
      <div style={{ fontSize: 72, fontWeight: 700, letterSpacing: "-0.03em" }}>What are you planning?</div>
      <div style={{ display: "flex", alignItems: "center", gap: 18, height: 120, padding: "0 20px 0 40px", background: app.bg, borderRadius: app.radius, boxShadow: app.shadow, border: `1px solid ${app.border}` }}>
        <div style={{ flex: 1, fontSize: 40 }}>{typed}<span style={{ opacity: frame < 130 && Math.floor(frame / 15) % 2 === 0 ? 1 : 0, color: app.accent }}>|</span></div>
        <div style={{ width: 76, height: 76, borderRadius: 22, display: "grid", placeItems: "center", background: searchOn ? app.accentSoft : "transparent", color: searchOn ? app.accent : app.muted }}>
          <Icon d={globe} size={36} />
        </div>
        <div style={{ width: 76, height: 76, borderRadius: 22, display: "grid", placeItems: "center", background: app.accent, transform: `scale(${1 - 0.08 * Math.sin(sent * Math.PI)})` }}>
          <Icon d={send} size={36} color="#fff" />
        </div>
      </div>
      <div style={{ fontSize: 28, color: app.accent, fontWeight: 600, opacity: rise(frame, 110, 16) }}>Web search is on</div>
    </div>
  );
};

// Beat 2: each person's wingman checks their own calendar and notes and shares only the answer.
const checks = [
  ["Alice", 60, ["Thursday or Friday evening works"]],
  ["Bob", 80, ["Thursday after 6 works", "Hasn't had sushi in a while"]],
  ["Carol", 100, ["Friday doesn't work", "Likes sushi"]],
  ["Dave", 120, ["Thursday after 7 works"]],
];
const Checks = ({ frame }) => (
  <div style={{ display: "flex", flexDirection: "column", gap: 56, alignItems: "center" }}>
    <div style={{ display: "flex", gap: 32 }}>
      {checks.map(([name, at, lines], i) => (
        <div key={name} style={{
          width: 400, minHeight: 390, padding: 36, background: app.bg, borderRadius: app.radius, boxShadow: app.shadow,
          border: `1px solid ${app.border}`, display: "flex", flexDirection: "column", gap: 22,
          opacity: rise(frame, i * 8), transform: `translateY(${(1 - rise(frame, i * 8)) * 30}px)`,
        }}>
          <div style={{ display: "flex", alignItems: "center", gap: 18 }}>
            <Avatar name={name} />
            <div style={{ fontSize: 38, fontWeight: 700 }}>{name}</div>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 10, fontSize: 23, color: app.muted }}>
            <Icon d={lock} size={22} /> Calendar and notes stay with {name}
          </div>
          <div style={{ height: 1, background: app.border }} />
          {frame < at
            ? <div style={{ display: "flex", alignItems: "center", gap: 14, fontSize: 26, color: app.muted }}><Spinner frame={frame} /> Checking</div>
            : lines.map((line, j) => (
              <div key={line} style={{ fontSize: 30, fontWeight: 600, lineHeight: 1.25, color: line.includes("doesn't") ? "#b3311e" : app.text, opacity: rise(frame, at + j * 12, 18) }}>{line}</div>
            ))}
        </div>
      ))}
    </div>
    <div style={{ fontSize: 48, fontWeight: 700, letterSpacing: "-0.02em", opacity: rise(frame, 165) }}>Thursday evening works for everyone</div>
  </div>
);

// Beat 3: public web search finds a sushi place and keeps its source.
const Search = ({ frame }) => (
  <div style={{ width: 1160, display: "flex", flexDirection: "column", gap: 36 }}>
    <div style={{ display: "flex", alignItems: "center", gap: 16, fontSize: 36, color: app.muted }}>
      <Icon d={globe} size={36} color={app.accent} />
      {frame < 55 ? <>Searching for sushi in Encinitas <Spinner frame={frame} size={32} /></> : "Sushi in Encinitas, Thursday evening"}
    </div>
    <div style={{
      padding: "48px 56px", background: app.bg, borderRadius: app.radius, boxShadow: app.shadow, border: `1px solid ${app.border}`,
      opacity: rise(frame, 55, 28), transform: `translateY(${(1 - rise(frame, 55, 28)) * 40}px)`,
      display: "flex", flexDirection: "column", gap: 14,
    }}>
      <div style={{ fontSize: 64, fontWeight: 750, letterSpacing: "-0.03em" }}>Kai Ola Sushi</div>
      <div style={{ fontSize: 34 }}>918 N Coast Hwy 101, Encinitas</div>
      <div style={{ fontSize: 34 }}>$31 to $50 per person</div>
      <div style={{ fontSize: 26, color: app.muted, marginTop: 10 }}>Source: opentable.com</div>
    </div>
  </div>
);

// Beat 4: the plan as an invite card; each person approves the exact terms, then it's agreed.
const approvals = [["Bob", 70], ["Dave", 100], ["Carol", 130], ["Alice", 160]];
const PlanCard = ({ frame, agreed }) => {
  const surface = interpolateColors(agreed, [0, 1], [app.bg, app.group]);
  return (
    <div style={{
      width: 1240, padding: "56px 64px", borderRadius: app.radius + 6, background: surface, boxShadow: app.shadow,
      opacity: rise(frame, 0, 28), transform: `translateY(${(1 - rise(frame, 0, 28)) * 40}px) scale(${1 + 0.02 * Math.sin(agreed * Math.PI)})`,
      display: "flex", flexDirection: "column", gap: 34,
    }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline" }}>
        <div style={{ fontSize: 34, fontWeight: 700 }}>Sushi night</div>
        <div style={{ fontSize: 34, fontWeight: 700, opacity: agreed }}>Agreed</div>
      </div>
      <div>
        <div style={{ fontSize: 96, fontWeight: 750, letterSpacing: "-0.035em", lineHeight: 1.05 }}>Thursday, January 10</div>
        <div style={{ fontSize: 44, marginTop: 10 }}>7:00 to 9:00 PM PST</div>
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "140px 1fr", rowGap: 14, fontSize: 34 }}>
        <div style={{ color: app.muted }}>Place</div><div style={{ fontWeight: 600 }}>Kai Ola Sushi, Encinitas</div>
        <div style={{ color: app.muted }}>Cost</div><div style={{ fontWeight: 600 }}>$31 to $50 each</div>
      </div>
      <div style={{ height: 1, background: agreed > 0.5 ? "rgb(29 29 31 / 0.15)" : app.border }} />
      <div style={{ display: "flex", gap: 52 }}>
        {approvals.map(([name, at]) => {
          const done = frame >= at;
          return (
            <div key={name} style={{ display: "flex", alignItems: "center", gap: 16 }}>
              <div style={{ transform: `scale(${1 + 0.12 * Math.sin(rise(frame, at, 14) * Math.PI)})` }}><Avatar name={name} size={60} /></div>
              <div>
                <div style={{ fontSize: 28, fontWeight: 650 }}>{name}</div>
                <div style={{ fontSize: 24, color: done ? app.text : app.muted }}>{done ? "Approved" : "Reviewing"}</div>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
};
