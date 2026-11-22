let seen: string | null = null
let switches: unknown = undefined

const fieldOf = (value: unknown, key: string): unknown =>
  typeof value === 'object' && value !== null ? Reflect.get(value, key) : undefined

const switchesOf = (text: string): unknown => {
  try {
    return fieldOf(JSON.parse(text), 'switches')
  } catch {
    return undefined
  }
}

export const bootSwitchOn = (name: string): boolean => {
  if (typeof document === 'undefined') return false
  const text = document.getElementById('agnes-bootstrap')?.textContent ?? ''
  if (text !== seen) {
    seen = text
    switches = text ? switchesOf(text) : undefined
  }
  return fieldOf(switches, name) === true
}
