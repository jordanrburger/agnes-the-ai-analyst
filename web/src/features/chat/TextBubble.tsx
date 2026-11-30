import type { ReactNode } from 'react'

/**
 * One stretch of answer text. It sits on the page with no fill, the way
 * flagship work assistants set answers, so cards, tables and charts stand
 * out and the person's own (tinted) messages read as theirs.
 */
export const TextBubble = ({ children }: { children: ReactNode }) => (
  <div className="tw:min-w-0 tw:max-w-full">{children}</div>
)
