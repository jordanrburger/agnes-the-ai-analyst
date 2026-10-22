import type { HistoryMessage } from './model'

export const historyFingerprint = (messages: readonly HistoryMessage[]) =>
  JSON.stringify(
    messages.map((m) => [
      m.id,
      m.role,
      m.content ?? '',
      m.parts?.length ?? 0,
      m.tool_calls?.length ?? 0,
      m.files?.length ?? 0,
    ]),
  )
