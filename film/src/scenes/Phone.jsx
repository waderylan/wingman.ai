import React from "react";
import { loadFont } from "@remotion/google-fonts/Inter";
import { avatarBg, avatarInk } from "../theme.js";

// A generic phone group text in the style people know from their own phones, for the dramatized scenes.
// Alice is the viewer. This is not the wingman.ai interface.
const phoneFont = `${loadFont("normal", { weights: ["400", "500", "600", "700"], subsets: ["latin"] }).fontFamily}, -apple-system, sans-serif`;

export const phoneThemes = {
  dark: { screen: "#000", bar: "rgb(28 28 30 / 0.94)", text: "#fff", meta: "#8e8e93", other: "#26252a", own: "#0a84ff", field: "#1c1c1e", edge: "#38383a", blue: "#0a84ff" },
  light: { screen: "#fff", bar: "rgb(246 246 246 / 0.96)", text: "#000", meta: "#8e8e93", other: "#e9e9eb", own: "#007aff", field: "#fff", edge: "#d1d1d6", blue: "#007aff" },
};

// The dramatized group-text scenes play at 80% of their original pace.
export const TEXT_SPEED = 0.8;

export const PHONE = { width: 500, height: 1010, bezel: 12, head: 168, foot: 92 };
export const LIST_HEIGHT = PHONE.height - 2 * PHONE.bezel - PHONE.head - PHONE.foot;

const Avatar = ({ name, size }) => (
  <div style={{ width: size, height: size, borderRadius: "50%", background: avatarBg(name), color: avatarInk(name), display: "grid", placeItems: "center", fontWeight: 600, fontSize: size * 0.45, flex: "none" }}>{name[0]}</div>
);

export const Phone = ({ theme, unread, children }) => (
  <div style={{ width: PHONE.width, height: PHONE.height, padding: PHONE.bezel, borderRadius: 78, background: "#0d0d0f", boxShadow: "0 0 0 2px #3a3a3e, 0 50px 120px -30px rgb(0 0 0 / 0.7)", fontFamily: phoneFont }}>
    <div style={{ position: "relative", width: "100%", height: "100%", borderRadius: 66, overflow: "hidden", background: theme.screen, color: theme.text }}>
      <div style={{ position: "absolute", inset: `${PHONE.head}px 0 ${PHONE.foot}px 0`, overflow: "hidden" }}>{children}</div>

      <div style={{ position: "absolute", top: 0, left: 0, right: 0, height: PHONE.head, background: theme.bar, borderBottom: `1px solid ${theme.edge}` }}>
        <div style={{ position: "absolute", top: 14, left: "50%", width: 120, height: 34, marginLeft: -60, borderRadius: 20, background: "#000" }} />
        <div style={{ position: "absolute", top: 18, left: 44, fontSize: 19, fontWeight: 600 }}>9:41</div>
        <div style={{ position: "absolute", top: 21, right: 40, display: "flex", gap: 3, alignItems: "flex-end" }}>
          {[6, 9, 12, 15].map((h) => <div key={h} style={{ width: 4, height: h, borderRadius: 1, background: theme.text }} />)}
          <div style={{ width: 28, height: 14, marginLeft: 6, borderRadius: 4, border: `1.5px solid ${theme.meta}`, padding: 1.5 }}><div style={{ width: "70%", height: "100%", borderRadius: 2, background: theme.text }} /></div>
        </div>
        <div style={{ position: "absolute", top: 76, left: 18, display: "flex", alignItems: "center", gap: 4 }}>
          <svg width="16" height="28" viewBox="0 0 12 20"><path d="M10 2 2 10l8 8" fill="none" stroke={theme.blue} strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" /></svg>
          {unread > 0 && <span style={{ minWidth: 30, height: 30, padding: "0 9px", borderRadius: 15, background: theme.blue, color: "#fff", display: "grid", placeItems: "center", fontSize: 17, fontWeight: 600 }}>{unread}</span>}
        </div>
        <div style={{ position: "absolute", top: 62, left: 0, right: 0, display: "flex", flexDirection: "column", alignItems: "center", gap: 6 }}>
          <div style={{ display: "flex" }}>
            {["Bob", "Carol", "Dave"].map((n, i) => <div key={n} style={{ marginLeft: i ? -12 : 0, borderRadius: "50%", boxShadow: `0 0 0 2px ${theme.screen}` }}><Avatar name={n} size={40} /></div>)}
          </div>
          <div style={{ fontSize: 16, display: "flex", alignItems: "center", gap: 4 }}>dinner this week?? <span style={{ color: theme.meta }}>›</span></div>
        </div>
      </div>

      <div style={{ position: "absolute", left: 0, right: 0, bottom: 0, height: PHONE.foot, background: theme.screen, display: "flex", alignItems: "flex-start", gap: 12, padding: "12px 16px" }}>
        <div style={{ width: 40, height: 40, borderRadius: "50%", background: theme.field, border: `1px solid ${theme.edge}`, display: "grid", placeItems: "center", color: theme.meta, fontSize: 28, lineHeight: 1 }}>+</div>
        <div style={{ flex: 1, height: 40, borderRadius: 20, border: `1px solid ${theme.edge}`, display: "flex", alignItems: "center", padding: "0 16px", color: theme.meta, fontSize: 18 }}>iMessage</div>
      </div>
    </div>
  </div>
);

// Marks each message as the first or last of a run from the same sender and estimates its height.
export const layout = (messages) => messages.map(([at, from, text], i) => {
  const first = messages[i - 1]?.[1] !== from;
  const last = messages[i + 1]?.[1] !== from;
  const named = first && from !== "Alice" && from !== "divider";
  const height = from === "divider" ? 30 : 49 + (named ? 23 : 0);
  return { at, from, text, last, named, height, gap: first ? 14 : 3 };
});

export const Bubble = ({ from, text, theme, named = true, last = true, style }) => {
  const own = from === "Alice";
  const color = own ? theme.own : theme.other;
  return (
    <div style={{ display: "flex", flexDirection: "column", alignItems: own ? "flex-end" : "flex-start", padding: "0 16px", ...style }}>
      {named && !own && <div style={{ fontSize: 15, color: theme.meta, margin: "0 0 4px 58px" }}>{from}</div>}
      <div style={{ display: "flex", alignItems: "flex-end", gap: 8 }}>
        {!own && <div style={{ width: 34, flex: "none" }}>{last && <Avatar name={from} size={34} />}</div>}
        <div style={{ position: "relative", maxWidth: 360, padding: "8px 16px", borderRadius: 21, fontSize: 24, lineHeight: 1.37, background: color, color: own ? "#fff" : theme.text }}>
          {text}
          {last && <Tail own={own} color={color} />}
        </div>
      </div>
    </div>
  );
};

// The curled corner on the last bubble of a run.
const Tail = ({ own, color }) => (
  <svg width="16" height="22" viewBox="0 0 16 22" style={{ position: "absolute", bottom: 0, [own ? "right" : "left"]: -6, transform: own ? "scaleX(-1)" : "none" }}>
    <path d="M16 0v22H1c5-2 9-7 9-16V0z" fill={color} />
  </svg>
);

// A centered timestamp: the day in bold, then the time.
export const Divider = ({ day, time, theme }) => (
  <div style={{ textAlign: "center", fontSize: 15, color: theme.meta, fontFamily: phoneFont }}><b style={{ fontWeight: 600 }}>{day}</b> {time}</div>
);

// A message notification banner, as it appears over a phone screen.
export const Notification = ({ text, style }) => (
  <div style={{ width: 420, display: "flex", gap: 14, padding: "14px 18px", borderRadius: 26, background: "rgb(44 44 46 / 0.94)", color: "#fff", fontFamily: phoneFont, boxShadow: "0 20px 50px rgb(0 0 0 / 0.5)", ...style }}>
    <div style={{ width: 46, height: 46, borderRadius: 11, background: "#34c759", display: "grid", placeItems: "center", flex: "none" }}>
      <svg width="28" height="28" viewBox="0 0 24 24"><path d="M12 4C6.5 4 2 7.6 2 12c0 2.3 1.2 4.4 3.2 5.8L4.5 21l3.6-1.9c1.2.4 2.5.6 3.9.6 5.5 0 10-3.6 10-8s-4.5-7.7-10-7.7z" fill="#fff" /></svg>
    </div>
    <div style={{ flex: 1, minWidth: 0 }}>
      <div style={{ display: "flex", justifyContent: "space-between", fontSize: 17 }}><b style={{ fontWeight: 600 }}>dinner this week??</b><span style={{ color: "#a1a1a6" }}>now</span></div>
      <div style={{ fontSize: 18, marginTop: 2, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>{text}</div>
    </div>
  </div>
);

export const Dramatization = () => (
  <div style={{ position: "absolute", left: 48, bottom: 36, fontFamily: phoneFont, fontSize: 22, color: "#8e8e96" }}>Dramatization</div>
);
