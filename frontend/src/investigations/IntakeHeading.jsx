import { useState } from 'react';
import TextType from './text-type/TextType';

const words = ['調查', '查案', '提問', '諮詢'];

function shuffleWords(previous) {
  const remaining = [...words];
  const round = [];
  while (remaining.length) {
    const candidates = round.length ? remaining : remaining.filter(word => word !== previous);
    const next = candidates[Math.floor(Math.random() * candidates.length)];
    round.push(next);
    remaining.splice(remaining.indexOf(next), 1);
  }
  return round;
}

export default function IntakeHeading() {
  const [round, setRound] = useState(shuffleWords);
  return <h1 className="intake-heading" aria-label="開始新的調查">
    <TextType as="span" prefix="開始新的" text={round} startOnVisible
      onSentenceComplete={(word, index) => {
        if (index === round.length - 1) setRound(shuffleWords(word));
      }}
      cursorStyle="bar" typeEffect="fade" mistakes={0.55} deletingSpeed="typing" pauseDuration={2200}
      cursorBlinkDuration={0.55} variableSpeed={{ min: 40, max: 170 }} />
  </h1>;
}
