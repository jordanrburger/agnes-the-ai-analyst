import type { HistoryMessage } from './model'

export const historyFingerprint = (messages: readonly HistoryMessage[]) => JSON.stringify(messages)
