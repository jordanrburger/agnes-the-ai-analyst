export const QUICK_PROMPTS = {
  rewrite: 'Rewrite this passage so it reads better.',
  shorten: 'Shorten this passage.',
  formal: 'Make this passage more formal.',
} as const

export type QuickPrompt = keyof typeof QUICK_PROMPTS

export function isQuickPrompt(value: unknown): value is QuickPrompt {
  return typeof value === 'string' && Object.prototype.hasOwnProperty.call(QUICK_PROMPTS, value)
}
