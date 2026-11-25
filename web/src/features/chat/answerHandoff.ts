import { writeBuilderPrefill } from '../agents-list/builderBrief'
import { NEW_ARTIFACT_DRAFT_KEY } from '../artifacts-filters/newArtifactApi'
import type { TranscriptItem } from './model'
import { messageText } from './segments'
import { userBlocks } from './userBlocks'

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

export const replyAfter = (items: readonly TranscriptItem[], index: number) => {
  for (let i = index + 1; i < items.length; i += 1) {
    const item = items[i]
    if (item?.kind !== 'message') continue
    if (item.message.role !== 'user') return ''
    return userBlocks(messageText(item.message.parts)).question.replace(/\s+/g, ' ').trim()
  }
  return ''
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
  if (!writeBuilderPrefill(agentBrief(question))) return false
  window.location.assign('/agents/build?new=1')
  return true
}
