import { writeBuilderPrefill } from '../agents-list/builderBrief'
import { builderRetired } from '../agents-list/model'
import { NEW_ARTIFACT_DRAFT_KEY } from '../artifacts-filters/newArtifactApi'
import type { TranscriptItem } from './model'
import { splitViews } from './genui/fence'
import { messageText } from './segments'
import { userBlocks, withoutWorkingCopy } from './userBlocks'

const TITLE_MAX = 120

export const answerTitle = (question: string) =>
  question.length > TITLE_MAX ? `${question.slice(0, TITLE_MAX - 1).trimEnd()}…` : question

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

export const agentBrief = (question: string) =>
  question
    ? `An agent that answers this for me and tells me what changed since last time: ${question}`
    : ''

export const handAnswerToArtifact = (markdown: string, question: string) => {
  try {
    localStorage.setItem(
      NEW_ARTIFACT_DRAFT_KEY,
      JSON.stringify({ title: answerTitle(question), markdown, at: Date.now() }),
    )
  } catch {
    return false
  }
  window.open('/artifacts?new=1', '_blank', 'noopener')
  return true
}

export const handQuestionToAgentBuilder = (question: string) => {
  if (builderRetired()) {
    window.location.assign(`/agents?brief=${encodeURIComponent(agentBrief(question))}`)
    return true
  }
  if (!writeBuilderPrefill(agentBrief(question))) return false
  window.location.assign('/agents/build?new=1')
  return true
}
