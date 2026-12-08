import { Easing } from "remotion";
import { loadFont } from "@remotion/google-fonts/Onest";
import { loadFont as loadBrand } from "@remotion/google-fonts/JosefinSans";

// Tokens copied from web/src/styles.css so the app scenes match the product.
export const light = {
  page: "#f6f5f2",
  bg: "#ffffff",
  surface: "#efede8",
  border: "#e6e3dc",
  text: "#1d1d1f",
  muted: "#5c5c63",
  accent: "#0d6f78",
  accentSoft: "#e0eff0",
  bad: "#b3311e",
  tail: "#8a5300",
  shadow: "0 2px 4px rgb(29 29 31 / 0.05), 0 60px 120px -40px rgb(29 29 31 / 0.45)",
};

export const dark = {
  page: "#121214",
  bg: "#1c1c1f",
  surface: "#2a2a2f",
  border: "#303036",
  text: "#f1f1f0",
  muted: "#a9a9b0",
  accent: "#52c4cd",
  accentSoft: "#163236",
  bad: "#ff8a78",
  tail: "#e7b04a",
  shadow: "0 2px 4px rgb(0 0 0 / 0.4), 0 60px 120px -40px rgb(0 0 0 / 0.9)",
};

// Light-mode group colors (--g-0 to --g-3).
export const groupColors = ["#f6ac8f", "#a6d8b8", "#b0cbf6", "#f6da82"];
export const radius = 34;

export const font = loadFont("normal", { weights: ["400", "500", "600", "700", "800"], subsets: ["latin"] }).fontFamily;
export const brandFont = loadBrand("normal", { weights: ["400"], subsets: ["latin"] }).fontFamily;
export const phoneFont = '-apple-system, "Segoe UI", Roboto, sans-serif';

export const people = {
  Alice: { hue: 200 },
  Bob: { hue: 28 },
  Carol: { hue: 330 },
  Dave: { hue: 140 },
};

export const avatarBg = (name) => `hsl(${people[name].hue} 62% 86%)`;
export const avatarInk = (name) => `hsl(${people[name].hue} 62% 28%)`;

// Product motion: slow ease-out, no overshoot.
export const calm = Easing.bezier(0.22, 1, 0.36, 1);
