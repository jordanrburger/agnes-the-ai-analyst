const OPEN = /```next_actions[ \t]*\r?\n/i
const ITEM = /^\s*[-*]\s+(.+?)\s*$/

export const NEXT_ACTIONS_MAX = 3

export interface ComposerSeed {
  text: string
  turnId: string | null
}

export const nextActionsOf = (markdown: string): string[] => {
  const found: string[] = []
  let rest = markdown
  for (;;) {
    const open = OPEN.exec(rest)
    if (!open) break
    const bodyStart = open.index + open[0].length
    const close = rest.indexOf('```', bodyStart)
    if (close === -1) break
    for (const line of rest.slice(bodyStart, close).split('\n')) {
      const text = ITEM.exec(line)?.[1]
      if (text) found.push(text)
    }
    rest = rest.slice(0, open.index) + rest.slice(close + 3)
  }
  return found.slice(0, NEXT_ACTIONS_MAX)
}

export const acceptBody = (seed: ComposerSeed, sent: string) =>
  seed.turnId
    ? {
        turn_id: seed.turnId,
        text: seed.text,
        source: 'model' as const,
        item_id: null,
        edited: sent.trim() !== seed.text.trim(),
      }
    : null
