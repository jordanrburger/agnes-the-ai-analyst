import type { TranscriptItem } from './model'
import { splitViews } from './genui/fence'
import { messageText } from './segments'
import { userBlocks, withoutWorkingCopy } from './userBlocks'

export const questionBefore = (items: readonly TranscriptItem[], index: number) => {
  for (let i = index - 1; i >= 0; i -= 1) {
    const item = items[i]
    if (item?.kind !== 'message' || item.message.role !== 'user') continue
    const text = userBlocks(messageText(item.message.parts)).question.replace(/\s+/g, ' ').trim()
    if (text) return text
  }
  return ''
}

export const askedBefore = (items: readonly TranscriptItem[], index: number) => {
  for (let i = index - 1; i >= 0; i -= 1) {
    const item = items[i]
    if (item?.kind !== 'message' || item.message.role !== 'user') continue
    const text = withoutWorkingCopy(messageText(item.message.parts)).trim()
    if (text) return text
  }
  return ''
}

export const replyAfter = (items: readonly TranscriptItem[], index: number) => {
  const replies: string[] = []
  for (const item of items.slice(index + 1)) {
    if (item.kind !== 'message') continue
    const text = messageText(item.message.parts)
    if (item.message.role === 'assistant') {
      if (splitViews(text).some((piece) => piece.kind === 'view')) break
      continue
    }
    if (item.message.role !== 'user') continue
    const reply = userBlocks(text).question.replace(/\s+/g, ' ').trim()
    if (reply) replies.push(reply)
  }
  return replies.join('\u0000')
}
