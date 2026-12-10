"use client";

import { useState } from "react";
import { limitAnswer } from "../../../lib/application";

function Answer({ question, text }: { question: string; text: string }) {
  const [limit, setLimit] = useState("");
  const answer = limitAnswer(text, limit ? Number(limit) : undefined);
  return (
    <div>
      <dt>{question}</dt>
      <dd>
        <label>Character limit
          <input type="number" min={0} step={1} value={limit} onChange={(event) => setLimit(event.target.value)} />
        </label>
        <textarea readOnly aria-label={question} value={answer} rows={2} />
        {answer !== text && <small>Shortened to fit. Review before copying.</small>}
      </dd>
    </div>
  );
}

export function FormAnswers({ answers }: { answers: readonly (readonly [string, string])[] }) {
  return <section><h2>Form answers</h2><dl className="form-answers">
    {answers.map(([question, text]) => <Answer key={question} question={question} text={text} />)}
  </dl></section>;
}
