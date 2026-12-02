import { Lexer, type Token } from 'marked'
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

const PROSE_CACHE_LIMIT = 500

const proseCache = new Map<string, boolean>()

export const isWidgetToken = (token: Token) => WIDGETS.has(token.type)

export const isBubbleProse = (source: string) => {
  const cached = proseCache.get(source)
  if (cached !== undefined) return cached
  const prose = !new Lexer().lex(source).some(isWidgetToken)
  if (proseCache.size >= PROSE_CACHE_LIMIT) proseCache.clear()
  proseCache.set(source, prose)
  return prose
}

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
