import { pluralWord, type KeyHint } from '../../patterns'

export const clarifySubmitLabel = (last: boolean, total: number) =>
  last ? `Send ${pluralWord(total, 'answer')}` : 'Next'

export const questionEyebrow = (title: string, current: number, total: number) =>
  total > 1 ? `Question ${current} of ${total}` : title

export const clarifyHints = (optionCount: number, last: boolean): KeyHint[] => [
  { keys: [`1–${optionCount + 1}`], label: 'choose' },
  { keys: ['↵'], label: last ? 'send' : 'next' },
  { keys: ['Esc'], label: 'skip' },
]
