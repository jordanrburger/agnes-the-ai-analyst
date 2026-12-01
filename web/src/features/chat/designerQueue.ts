import { EMPTY_TAKEN, type TakenAttachments } from './attachments'

export interface DesignerQueue {
  text: string
  taken: TakenAttachments
}

export function queueDesignerPrompt(
  prev: DesignerQueue | null,
  text: string,
  taken: TakenAttachments = EMPTY_TAKEN,
): DesignerQueue {
  if (!prev) return { text, taken }
  return {
    text: `${prev.text}\n\n${text}`,
    taken: {
      uploads: [...prev.taken.uploads, ...taken.uploads],
      artifacts: [...prev.taken.artifacts, ...taken.artifacts],
    },
  }
}
