import { Fragment } from "react";

const PLACEHOLDER = /(<[A-Z][A-Z_]*_\d+>)/g;

/** Renders text with gateway placeholders such as <EMAIL_1> shown as highlighted chips. */
export function Masked({ text }: { text: string }) {
  const parts = text.split(PLACEHOLDER);
  return (
    <>
      {parts.map((part, i) =>
        i % 2 === 1 ? (
          <span key={i} className="chip" title="Masked by the gateway before reaching the model">{part}</span>
        ) : (
          <Fragment key={i}>{part}</Fragment>
        ),
      )}
    </>
  );
}
