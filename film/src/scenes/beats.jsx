import React from "react";
import { useCurrentFrame } from "remotion";
import { Avatar, Card, Icon, Spinner, Stage, Switch, Wordmark, icons, rise } from "../ui.jsx";
import { dark, groupColors, light, radius } from "../theme.js";

// Product beats. Each shows one real capability of wingman.ai, redrawn from the app's screens and copy.

// Alice describes the dinner once, with web search on.
const request = "Dinner with Bob, Carol and Dave this week";
export const Ask = () => {
  const frame = useCurrentFrame();
  const typed = request.slice(0, Math.max(0, Math.floor((frame - 14) / 1.3)));
  const searchOn = frame >= 76;
  return (
    <Stage caption="Say it once.">
      <Card style={{ width: 1000, overflow: "hidden" }}>
        <div style={{ height: 84, display: "flex", alignItems: "center", padding: "0 40px", borderBottom: `1px solid ${light.border}` }}><Wordmark size={22} /></div>
        <div style={{ padding: "64px 56px 72px", display: "flex", flexDirection: "column", gap: 32 }}>
          <div style={{ fontSize: 56, fontWeight: 700, letterSpacing: "-0.03em" }}>What are you planning?</div>
          <div style={{ display: "flex", alignItems: "center", gap: 14, height: 100, padding: "0 16px 0 32px", borderRadius: 24, border: `1px solid ${light.border}`, background: light.page }}>
            <div style={{ flex: 1, fontSize: 32 }}>{typed}<span style={{ color: light.accent, opacity: Math.floor(frame / 15) % 2 ? 0 : 1 }}>|</span></div>
            <div style={{ width: 68, height: 68, borderRadius: 20, display: "grid", placeItems: "center", background: searchOn ? light.accentSoft : "transparent", color: searchOn ? light.accent : light.muted }}><Icon d={icons.globe} size={32} /></div>
            <div style={{ width: 68, height: 68, borderRadius: 20, display: "grid", placeItems: "center", background: light.accent }}><Icon d={icons.send} size={32} color="#fff" /></div>
          </div>
          <div style={{ fontSize: 26, fontWeight: 600, color: light.accent, opacity: rise(frame, 76, 14) }}>Web search is on</div>
        </div>
      </Card>
    </Stage>
  );
};

// Carol tells her own wingman about a work dinner; it writes her calendar and shows the result.
export const PrivateChat = () => {
  const frame = useCurrentFrame();
  const t = dark;
  return (
    <Stage caption="Tell your wingman." t={t} side="right">
      <Card t={t} style={{ width: 960, padding: "40px 48px 56px", display: "flex", flexDirection: "column", gap: 30 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 18 }}>
          <Avatar name="Carol" size={56} />
          <div style={{ fontSize: 32, fontWeight: 700, flex: 1 }}>Carol</div>
          <div style={{ display: "flex", alignItems: "center", gap: 10, fontSize: 24, color: t.muted }}><Icon d={icons.lock} size={22} /> Private</div>
        </div>
        <div style={{ height: 1, background: t.border }} />
        <div style={{ alignSelf: "flex-end", padding: "16px 26px", borderRadius: 28, background: "#155e65", color: "#fff", fontSize: 32, opacity: rise(frame, 10, 16) }}>work dinner friday 6 to 10</div>
        <div style={{ display: "flex", alignItems: "center", gap: 22, padding: "24px 28px", borderRadius: 22, background: t.surface, opacity: rise(frame, 44, 20), transform: `translateY(${(1 - rise(frame, 44, 20)) * 20}px)` }}>
          <Icon d={icons.calendar} size={36} color={t.accent} />
          <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
            <div style={{ fontSize: 30 }}><span style={{ fontWeight: 700 }}>Added</span> Work dinner</div>
            <div style={{ fontSize: 26, color: t.muted }}>Friday, January 11, 6:00 to 10:00 PM</div>
          </div>
        </div>
        <div style={{ fontSize: 28, color: t.text, opacity: rise(frame, 66, 16) }}>It's on your calendar.</div>
      </Card>
    </Stage>
  );
};

// Carol joins the dinner and chooses what her wingman may share with this group.
export const Sharing = () => {
  const frame = useCurrentFrame();
  const t = dark;
  const reasonsOn = frame < 58;
  const row = (icon, label, on, focus) => (
    <div style={{ display: "flex", alignItems: "center", gap: 20, padding: "22px 0", borderTop: `1px solid ${t.border}`, opacity: focus || frame < 50 ? 1 : 0.55 }}>
      <Icon d={icon} size={32} color={t.muted} />
      <div style={{ flex: 1, fontSize: 32, fontWeight: 600 }}>{label}</div>
      <Switch on={on} t={t} />
    </div>
  );
  return (
    <Stage caption="You choose what's shared." t={t}>
      <Card t={t} style={{ width: 900, padding: "44px 52px 40px" }}>
        <div style={{ fontSize: 46, fontWeight: 750, letterSpacing: "-0.03em" }}>Join Sushi night</div>
        <div style={{ fontSize: 26, color: t.muted, margin: "8px 0 26px" }}>Alice invited you</div>
        {row(icons.calendar, "Busy times", true)}
        {row(icons.list, "Reasons", reasonsOn, true)}
        {row(icons.dollar, "Limit on cost", true)}
        <div style={{ marginTop: 24, height: 76, borderRadius: 18, background: t.accent, color: "#062326", display: "grid", placeItems: "center", fontSize: 30, fontWeight: 700 }}>Join</div>
      </Card>
    </Stage>
  );
};

// Each wingman checks its own person's calendar and notes and shares only the answer.
const checks = [
  ["Alice", 34, ["Thursday or Friday evening works"]],
  ["Bob", 46, ["Thursday after 6 works", "Hasn't had sushi in a while"]],
  ["Carol", 58, ["Friday doesn't work"]],
  ["Dave", 70, ["Thursday after 7 works"]],
];
export const Checks = () => {
  const frame = useCurrentFrame();
  return (
    <Stage caption="Checked in private." side="right">
      <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 26, width: 1060 }}>
        {checks.map(([name, at, lines], i) => (
          <Card key={name} style={{ padding: "30px 34px", minHeight: 250, display: "flex", flexDirection: "column", gap: 16, opacity: rise(frame, i * 6) }}>
            <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
              <Avatar name={name} size={54} />
              <div style={{ fontSize: 32, fontWeight: 700, flex: 1 }}>{name}</div>
              <Icon d={icons.lock} size={24} color={light.muted} />
            </div>
            {frame < at
              ? <div style={{ display: "flex", alignItems: "center", gap: 12, fontSize: 26, color: light.muted }}><Spinner frame={frame} /> Checking calendar and notes</div>
              : lines.map((line, j) => <div key={line} style={{ fontSize: 29, fontWeight: 600, lineHeight: 1.25, color: line.includes("doesn't") ? light.bad : light.text, opacity: rise(frame, at + j * 10, 16) }}>{line}</div>)}
          </Card>
        ))}
      </div>
    </Stage>
  );
};

// Public web search finds a place that fits and keeps the source.
export const Search = () => {
  const frame = useCurrentFrame();
  return (
    <Stage caption="Found, with sources.">
      <div style={{ width: 980, display: "flex", flexDirection: "column", gap: 28 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 14, fontSize: 32, color: light.muted }}>
          <Icon d={icons.globe} size={32} color={light.accent} />
          {frame < 34 ? <>Searching for sushi in Encinitas <Spinner frame={frame} size={28} /></> : "Sushi in Encinitas, Thursday evening"}
        </div>
        <Card style={{ padding: "48px 56px", display: "flex", flexDirection: "column", gap: 12, opacity: rise(frame, 34, 24), transform: `translateY(${(1 - rise(frame, 34, 24)) * 30}px)` }}>
          <div style={{ fontSize: 66, fontWeight: 750, letterSpacing: "-0.035em" }}>Kai Ola Sushi</div>
          <div style={{ fontSize: 32 }}>918 N Coast Hwy 101, Encinitas</div>
          <div style={{ fontSize: 32 }}>$31 to $50 per person</div>
          <div style={{ fontSize: 24, color: light.muted, marginTop: 10 }}>Source: opentable.com</div>
        </Card>
      </div>
    </Stage>
  );
};

// Dave's notes conflict with the plan, so his wingman asks him one question instead of guessing.
export const Question = () => {
  const frame = useCurrentFrame();
  const t = dark;
  const tapped = frame >= 64;
  const press = 1 - 0.06 * Math.sin(rise(frame, 60, 10) * Math.PI);
  return (
    <Stage caption="Asked only when it matters." t={t} side="right">
      <Card t={t} style={{ width: 960, padding: "44px 52px", display: "flex", flexDirection: "column", gap: 28 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
          <Avatar name="Dave" size={52} />
          <div style={{ fontSize: 28, color: t.muted }}>Sushi night</div>
        </div>
        <div style={{ fontSize: 38, fontWeight: 600, lineHeight: 1.3 }}>Thursday dinner runs until 9 PM. Your notes say you keep weeknights early. Does this one work?</div>
        {tapped && frame >= 80
          ? <div style={{ fontSize: 30, fontWeight: 700, color: t.accent, opacity: rise(frame, 80, 14) }}>Answered: It's fine this time</div>
          : <div style={{ display: "flex", gap: 16 }}>
            <div style={{ height: 72, padding: "0 30px", borderRadius: 18, background: t.surface, display: "grid", placeItems: "center", fontSize: 28, fontWeight: 600 }}>Doesn't work for me</div>
            <div style={{ height: 72, padding: "0 30px", borderRadius: 18, background: t.accent, color: "#062326", display: "grid", placeItems: "center", fontSize: 28, fontWeight: 700, transform: `scale(${press})` }}>It's fine this time</div>
          </div>}
      </Card>
    </Stage>
  );
};

// The plan as an invite card; each person approves the exact terms, then it's agreed.
const approvals = [["Bob", 50], ["Dave", 74], ["Carol", 98], ["Alice", 122]];
const wash = "#f6e5dc";
export const Agreed = () => {
  const frame = useCurrentFrame();
  const agreed = rise(frame, 140, 26);
  return (
    <Stage caption="Everyone's in." background={wash}>
      <div style={{
        width: 1080, padding: "52px 60px", borderRadius: radius + 6, background: agreed > 0.5 ? groupColors[0] : light.bg,
        boxShadow: light.shadow, display: "flex", flexDirection: "column", gap: 30, fontFamily: "inherit",
        transform: `scale(${1 + 0.025 * Math.sin(agreed * Math.PI)})`,
      }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline" }}>
          <div style={{ fontSize: 32, fontWeight: 700 }}>Sushi night</div>
          <div style={{ fontSize: 32, fontWeight: 750, opacity: agreed }}>Agreed</div>
        </div>
        <div>
          <div style={{ fontSize: 92, fontWeight: 750, letterSpacing: "-0.04em", lineHeight: 1.02 }}>Thursday, January 10</div>
          <div style={{ fontSize: 40, marginTop: 10 }}>7:00 to 9:00 PM PST</div>
        </div>
        <div style={{ display: "grid", gridTemplateColumns: "120px 1fr", rowGap: 12, fontSize: 32 }}>
          <div style={{ color: light.muted }}>Place</div><div style={{ fontWeight: 600 }}>Kai Ola Sushi, Encinitas</div>
          <div style={{ color: light.muted }}>Cost</div><div style={{ fontWeight: 600 }}>$31 to $50 each</div>
        </div>
        <div style={{ height: 1, background: "rgb(29 29 31 / 0.14)" }} />
        <div style={{ display: "flex", gap: 44 }}>
          {approvals.map(([name, at]) => (
            <div key={name} style={{ display: "flex", alignItems: "center", gap: 14 }}>
              <div style={{ transform: `scale(${1 + 0.14 * Math.sin(rise(frame, at, 14) * Math.PI)})` }}><Avatar name={name} size={58} /></div>
              <div>
                <div style={{ fontSize: 27, fontWeight: 650 }}>{name}</div>
                <div style={{ fontSize: 23, color: frame >= at ? light.text : light.muted }}>{frame >= at ? "Approved" : "Reviewing"}</div>
              </div>
            </div>
          ))}
        </div>
      </div>
    </Stage>
  );
};

// Other plans use the same flow.
const others = [
  ["Ski weekend", "Feb 14 to 16", "Mammoth Lakes", groupColors[2]],
  ["Game night", "Friday, Jan 18", "Dave's place", groupColors[1]],
  ["Mom's birthday", "Sunday, Jan 27", "Brunch, 11 AM", groupColors[3]],
];
export const Groups = () => {
  const frame = useCurrentFrame();
  return (
    <Stage caption="Any plan." side="right">
      <div style={{ position: "relative", width: 1000, height: 640 }}>
        {others.map(([title, date, place, color], i) => {
          const p = rise(frame, 6 + i * 10, 26);
          return (
            <div key={title} style={{
              position: "absolute", left: 20 + i * 210, top: 10 + i * 205, width: 520, padding: "40px 44px", borderRadius: radius,
              background: color, boxShadow: light.shadow, color: light.text, opacity: p,
              transform: `translateY(${(1 - p) * 50}px) rotate(${(i - 1) * 4}deg)`,
            }}>
              <div style={{ fontSize: 30, fontWeight: 700 }}>{title}</div>
              <div style={{ fontSize: 58, fontWeight: 750, letterSpacing: "-0.035em", marginTop: 14 }}>{date}</div>
              <div style={{ fontSize: 30, marginTop: 8 }}>{place}</div>
            </div>
          );
        })}
      </div>
    </Stage>
  );
};
