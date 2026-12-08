import { Easing } from "remotion";
import { loadFont } from "@remotion/google-fonts/Onest";

// Light-theme tokens copied from web/src/styles.css so the app scenes match the product.
export const app = {
  page: "#f6f5f2",
  bg: "#ffffff",
  surface: "#efede8",
  border: "#e6e3dc",
  text: "#1d1d1f",
  muted: "#5c5c63",
  accent: "#0d6f78",
  accentSoft: "#e0eff0",
  ok: "#19734a",
  group: "#f6ac8f",
  shadow: "0 1px 2px rgb(29 29 31 / 0.05), 0 30px 60px -30px rgb(29 29 31 / 0.35)",
  radius: 34,
};

export const font = loadFont("normal", { weights: ["400", "500", "600", "700", "800"], subsets: ["latin"] }).fontFamily;
export const phoneFont = '-apple-system, "Segoe UI", Roboto, sans-serif';

export const people = {
  Alice: { hue: 200 },
  Bob: { hue: 28 },
  Carol: { hue: 330 },
  Dave: { hue: 140 },
};

export const avatarBg = (name) => `hsl(${people[name].hue} 62% 86%)`;
export const avatarInk = (name) => `hsl(${people[name].hue} 62% 28%)`;

// Act 2 motion: slow ease-out, no overshoot.
export const calm = Easing.bezier(0.22, 1, 0.36, 1);
