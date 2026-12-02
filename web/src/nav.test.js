import assert from "node:assert/strict";
import { test } from "node:test";
import { reachable, tabsFor } from "./nav.js";

const hosted = { representative: { kind: "hosted", name: "Alice", chat: true } };
const connected = (chat) => ({ representative: { kind: "connected", name: "Dave's agent", chat } });

test("a hosted account keeps every tab and cannot open Reconnect", () => {
  assert.deepEqual(tabsFor(hosted).map((t) => t.label), ["Home", "Calendar", "Notes", "Chat", "Friends", "Rules"]);
  assert.equal(reachable("/calendar", hosted), true);
  assert.equal(reachable("/reconnect", hosted), false);
});

test("a connected account has Home, Chat when its agent chats, and Friends", () => {
  assert.deepEqual(tabsFor(connected(true)).map((t) => t.label), ["Home", "Chat", "Friends"]);
  assert.deepEqual(tabsFor(connected(false)).map((t) => t.label), ["Home", "Friends"]);
});

test("a connected account is sent Home from personal screens and from Chat its agent lacks", () => {
  for (const path of ["/calendar", "/calendar?date=2030-01-07", "/notes", "/notes/3", "/rules"]) {
    assert.equal(reachable(path, connected(true)), false, path);
  }
  assert.equal(reachable("/chat", connected(false)), false);
  for (const path of ["/", "/chat", "/friends", "/new", "/groups/dinner", "/setup", "/reconnect"]) {
    assert.equal(reachable(path, connected(true)), true, path);
  }
});
