import React from "react";
import { AbsoluteFill, Sequence } from "remotion";
import { Agreed, Ask, Checks, Groups, PrivateChat, Question, Search, Sharing } from "./beats.jsx";

// The product act: the same dinner planned in wingman.ai, one capability per beat. Lengths in frames.
const beats = [
  [Ask, 110],
  [PrivateChat, 120],
  [Sharing, 115],
  [Checks, 130],
  [Search, 105],
  [Question, 120],
  [Agreed, 210],
  [Groups, 90],
];

export const PLANNING_FRAMES = beats.reduce((sum, [, length]) => sum + length, 0);

export const Planning = () => {
  let from = 0;
  return (
    <AbsoluteFill>
      {beats.map(([Beat, length], i) => {
        const start = from;
        from += length;
        return <Sequence key={i} from={start} durationInFrames={length}><Beat /></Sequence>;
      })}
    </AbsoluteFill>
  );
};
