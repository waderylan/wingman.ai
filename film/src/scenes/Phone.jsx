import React from "react";
import { avatarBg, avatarInk, phoneFont } from "../theme.js";

// A generic group-text thread, drawn for the dramatized scenes. Alice is the viewer.
export const phoneThemes = {
  dark: { frame: "#111113", body: "#000", head: "#1c1c1f", text: "#f5f5f7", meta: "#9a9aa2", other: "#2c2c30", own: "#2f7cf6", edge: "#2a2a2e" },
  light: { frame: "#ffffff", body: "#ffffff", head: "#f7f7f8", text: "#1d1d1f", meta: "#6c6c73", other: "#e9e9eb", own: "#2f7cf6", edge: "#e2e2e6" },
};

// The dramatized group-text scenes play at 80% of their original pace.
export const TEXT_SPEED = 0.8;

export const PHONE = { width: 820, height: 900, head: 120 };

export const Avatar = ({ name, size = 44 }) => (
  <div style={{
    width: size, height: size, borderRadius: "50%", background: avatarBg(name), color: avatarInk(name),
    display: "grid", placeItems: "center", fontWeight: 700, fontSize: size * 0.42, flex: "none",
  }}>{name[0]}</div>
);

export const Phone = ({ theme, unread, children }) => (
  <div style={{
    width: PHONE.width, height: PHONE.height, borderRadius: 64, background: theme.frame, overflow: "hidden",
    border: `2px solid ${theme.edge}`, fontFamily: phoneFont, color: theme.text, position: "relative",
    boxShadow: "0 40px 120px -40px rgb(0 0 0 / 0.6)",
  }}>
    <div style={{
      height: PHONE.head, background: theme.head, borderBottom: `1px solid ${theme.edge}`,
      display: "flex", alignItems: "center", gap: 18, padding: "0 36px", position: "relative", zIndex: 2,
    }}>
      <div style={{ display: "flex" }}>
        {["Bob", "Carol", "Dave"].map((n, i) => <div key={n} style={{ marginLeft: i ? -12 : 0 }}><Avatar name={n} size={52} /></div>)}
      </div>
      <div style={{ flex: 1 }}>
        <div style={{ fontSize: 30, fontWeight: 650 }}>dinner this week??</div>
        <div style={{ fontSize: 21, color: theme.meta }}>Bob, Carol, Dave</div>
      </div>
      {unread > 0 && <div style={{
        minWidth: 52, height: 44, padding: "0 14px", borderRadius: 22, background: "#ff3b30", color: "#fff",
        display: "grid", placeItems: "center", fontSize: 24, fontWeight: 700,
      }}>{unread}</div>}
    </div>
    <div style={{ position: "absolute", inset: `${PHONE.head}px 0 0 0`, background: theme.body, overflow: "hidden" }}>
      {children}
    </div>
  </div>
);

export const Bubble = ({ from, text, theme, style }) => {
  const own = from === "Alice";
  return (
    <div style={{ display: "flex", flexDirection: "column", alignItems: own ? "flex-end" : "flex-start", ...style }}>
      {!own && <div style={{ fontSize: 20, color: theme.meta, margin: "0 0 4px 74px" }}>{from}</div>}
      <div style={{ display: "flex", alignItems: "flex-end", gap: 12 }}>
        {!own && <Avatar name={from} size={46} />}
        <div style={{
          maxWidth: 560, padding: "12px 22px", borderRadius: 28, fontSize: 31, lineHeight: 1.3,
          background: own ? theme.own : theme.other, color: own ? "#fff" : theme.text,
        }}>{text}</div>
      </div>
    </div>
  );
};

export const Divider = ({ text, theme }) => (
  <div style={{ textAlign: "center", fontSize: 21, color: theme.meta, fontWeight: 600 }}>{text}</div>
);

export const Dramatization = () => (
  <div style={{ position: "absolute", left: 48, bottom: 36, fontFamily: phoneFont, fontSize: 22, color: "#8e8e96" }}>Dramatization</div>
);
