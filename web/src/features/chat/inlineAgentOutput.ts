let seen: string | null = null
let on = false

const fieldOf = (value: unknown, key: string): unknown =>
  typeof value === 'object' && value !== null ? Reflect.get(value, key) : undefined

const switchedOn = (text: string): boolean => {
  try {
    return fieldOf(fieldOf(JSON.parse(text), 'switches'), 'inline_agent_output') === true
  } catch {
    return false
  }
}

export const inlineAgentOutputOn = (): boolean => {
  if (typeof document === 'undefined') return false
  const text = document.getElementById('agnes-bootstrap')?.textContent ?? ''
  if (text === seen) return on
  seen = text
  on = text ? switchedOn(text) : false
  return on
}
