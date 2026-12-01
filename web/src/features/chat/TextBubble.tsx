import { createContext, useContext, type ReactNode } from 'react'

export const AnswerBubblesContext = createContext(false)

export const TextBubble = ({ children }: { children: ReactNode }) =>
  useContext(AnswerBubblesContext) ? (
    <div
      data-answer-bubble
      className="tw:w-fit tw:max-w-full tw:rounded-2xl tw:bg-muted tw:px-3 tw:py-2"
    >
      {children}
    </div>
  ) : (
    <div className="tw:min-w-0 tw:max-w-full">{children}</div>
  )
