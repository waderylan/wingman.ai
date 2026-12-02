// What the top navigation and routes offer, by the kind of representative the account has.
const TABS = [
  { to: "/", label: "Home", icon: "home" },
  { to: "/calendar", label: "Calendar", icon: "calendar", hosted: true },
  { to: "/notes", label: "Notes", icon: "file-text", hosted: true },
  { to: "/chat", label: "Chat", icon: "message-square" },
  { to: "/friends", label: "Friends", icon: "users" },
  { to: "/rules", label: "Rules", icon: "list-checks", hosted: true },
];

export const isConnected = (me) => me?.representative?.kind === "connected";

// A connected account has no personal records here, and Chat only when its agent chats.
export function tabsFor(me) {
  if (!isConnected(me)) return TABS;
  return TABS.filter((tab) => !tab.hosted && (tab.to !== "/chat" || me.representative.chat));
}

// Whether the account has this screen; the rest open Home.
export function reachable(path, me) {
  const base = path.split("?")[0];
  if (base === "/reconnect") return isConnected(me);
  if (!isConnected(me)) return true;
  if (base === "/chat") return Boolean(me.representative.chat);
  return !/^\/(calendar|notes|rules)(\/|$)/.test(base);
}
