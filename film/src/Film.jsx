import React from "react";
import { AbsoluteFill, Sequence } from "remotion";
import { Chaos, CHAOS_FRAMES } from "./scenes/Chaos.jsx";
import { Unanswered, UNANSWERED_FRAMES } from "./scenes/Unanswered.jsx";
import { Turn, TURN_FRAMES } from "./scenes/Turn.jsx";
import { Planning, PLANNING_FRAMES } from "./scenes/Planning.jsx";
import { Close } from "./scenes/Close.jsx";

// Scene lengths in frames at 30 fps.
const scenes = [
  [Chaos, CHAOS_FRAMES],
  [Unanswered, UNANSWERED_FRAMES],
  [Turn, TURN_FRAMES],
  [Planning, PLANNING_FRAMES],
  [Close, 250],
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
