import { useState } from 'react'
import { Note } from '../../patterns'
import type { OutsideContentState, OutsideSource } from './model'

const KIND_PHRASES: Readonly<Record<string, string>> = {
  web: 'a web page',
  mail: 'an email',
  search: 'a web search',
  connector: 'a connector',
  bash: 'a command',
  unknown: 'an unclassified source',
  cap: 'an earlier read',
}

const clock = (iso: string | undefined): string => {
  if (!iso) return ''
  const at = new Date(iso)
  return Number.isNaN(at.getTime())
    ? ''
    : at.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
}

const describe = (source: OutsideSource): string => {
  const phrase = KIND_PHRASES[source.kind] ?? 'an outside source'
  const named = source.label ? `${phrase} on ${source.label}` : phrase
  const at = clock(source.firstSeenAt)
  return at ? `${named} at ${at}` : named
}

export const OutsideContentBanner = ({
  state,
  onClear,
}: {
  state: OutsideContentState
  onClear: () => Promise<void>
}) => {
  const [busy, setBusy] = useState(false)
  if (!state.tainted) return null
  const sources = state.sources.map(describe).join(', ')
  return (
    <Note
      tone="warn"
      role="status"
      actions={[
        {
          label: busy ? 'Clearing…' : 'I have checked the content',
          onClick: () => {
            if (busy) return
            setBusy(true)
            void onClear().finally(() => setBusy(false))
          },
        },
      ]}
    >
      {`This conversation read content from outside Agnes${sources ? `: ${sources}` : ''}. Changes your administrator allows will wait for you.`}
    </Note>
  )
}
