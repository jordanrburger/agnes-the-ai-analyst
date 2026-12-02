import { Note } from '../../patterns'
import { loadFailureText, type LoadFailure } from '../agent-settings/autonomyModel'

export interface SectionChrome {
  number: number
  id: string
  open: boolean
  onOpenChange: (open: boolean) => void
}

export function SectionLoadFailure({ kind, what }: { kind: LoadFailure; what: string }) {
  return (
    <Note
      tone={kind === 'error' ? 'danger' : 'neutral'}
      role={kind === 'error' ? 'alert' : undefined}
    >
      {loadFailureText(kind, what)}
    </Note>
  )
}
