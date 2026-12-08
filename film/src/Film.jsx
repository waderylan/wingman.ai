import React from "react";
import { AbsoluteFill, Sequence } from "remotion";
import { Chaos } from "./scenes/Chaos.jsx";
import { Unanswered } from "./scenes/Unanswered.jsx";
import { Turn } from "./scenes/Turn.jsx";
import { Planning } from "./scenes/Planning.jsx";
import { Close } from "./scenes/Close.jsx";

// Scene lengths in frames at 30 fps.
const scenes = [
  [Chaos, 370],
  [Unanswered, 110],
  [Turn, 120],
  [Planning, 840],
  [Close, 300],
];

export const FILM_FRAMES = scenes.reduce((sum, [, length]) => sum + length, 0);

export const Film = () => {
  let from = 0;
  return (
    <AbsoluteFill style={{ background: "#000" }}>
      {scenes.map(([Scene, length], i) => {
        const start = from;
        from += length;
        return <Sequence key={i} from={start} durationInFrames={length}><Scene /></Sequence>;
      })}
    </AbsoluteFill>
  );
};
