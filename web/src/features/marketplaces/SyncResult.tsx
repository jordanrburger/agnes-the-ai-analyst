import { Note } from '../../patterns'

export function SyncResultBody({ ok, text }: { ok: boolean; text: string }) {
  return (
    <Note tone={ok ? 'neutral' : 'warn'}>
      <pre>{text}</pre>
    </Note>
  )
}
