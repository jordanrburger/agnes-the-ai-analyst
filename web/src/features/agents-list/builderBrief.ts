export const BUILDER_BRIEF_KEY = 'agnes.agentBuilder.brief'
export const BUILDER_PREFILL_KEY = 'agnes.agentBuilder.prefill'

export function writeBuilderBrief(text: string): void {
  try {
    const brief = text.trim()
    if (brief) sessionStorage.setItem(BUILDER_BRIEF_KEY, brief)
    else sessionStorage.removeItem(BUILDER_BRIEF_KEY)
  } catch {
    return
  }
}
