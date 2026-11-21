const FRESH_MS = 30_000

let pending: { text: string; at: number } | null = null

export function noteHandled(text: string): void {
  pending = { text, at: Date.now() }
}

export function takeHandled(): string | null {
  const note = pending
  pending = null
  return note && Date.now() - note.at < FRESH_MS ? note.text : null
}
