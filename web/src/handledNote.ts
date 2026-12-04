const FRESH_MS = 30_000

interface HandledAction {
  label: string
  onClick: () => void
}

let pending: { text: string; at: number; action?: HandledAction } | null = null

export function noteHandled(text: string, action?: HandledAction): void {
  pending = { text, at: Date.now(), action }
}

export function takeHandled(): string | null {
  return takeHandledNote()?.text ?? null
}

/** The note and an optional action (such as Undo) for the "Handled" toast, once. */
export function takeHandledNote(): { text: string; action?: HandledAction } | null {
  const note = pending
  pending = null
  return note && Date.now() - note.at < FRESH_MS ? { text: note.text, action: note.action } : null
}
