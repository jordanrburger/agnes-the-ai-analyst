import { Lexer } from 'marked'
import { createContext, useContext, type ReactNode } from 'react'

export const AnswerBubblesContext = createContext(false)

const InBubbleContext = createContext(false)

export const useInBubble = () => useContext(InBubbleContext)

export const TextBubble = ({ children }: { children: ReactNode }) => (
  <div className="tw:min-w-0 tw:max-w-full">
    <InBubbleContext.Provider value={useContext(AnswerBubblesContext)}>
      {children}
    </InBubbleContext.Provider>
  </div>
)

const WIDGETS = new Set(['table', 'code', 'html'])

export const isBubbleProse = (source: string) =>
  !new Lexer().lex(source).some((token) => WIDGETS.has(token.type))

export interface BubbleEntry {
  node: ReactNode
  prose: boolean
}

export const inBubbles = (entries: readonly BubbleEntry[]): ReactNode[] => {
  const out: ReactNode[] = []
  let run: ReactNode[] = []
  const flush = () => {
    if (run.length === 0) return
    out.push(
      <div
        key={`bubble-${out.length}`}
        data-answer-bubble
        className="tw:w-fit tw:max-w-full tw:rounded-xl tw:bg-muted tw:px-3 tw:py-2 tw:wrap-anywhere"
      >
        {run}
      </div>,
    )
    run = []
  }
  for (const entry of entries) {
    if (entry.prose) run.push(entry.node)
    else {
      flush()
      out.push(entry.node)
    }
  }
  flush()
  return out
}
