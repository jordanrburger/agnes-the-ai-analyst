import { Fragment, useState, type ReactNode } from 'react'
import { Note, Timestamp } from '../../patterns'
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

const describe = (source: OutsideSource): ReactNode => {
  const phrase = KIND_PHRASES[source.kind] ?? 'an outside source'
  const named = source.label ? `${phrase} on ${source.label}` : phrase
  if (!source.firstSeenAt) return named
  return (
    <>
      {named} (<Timestamp value={source.firstSeenAt} />)
    </>
  )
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
  const sources = state.sources.map((source, index) => (
    <Fragment key={`${source.kind}:${source.label}:${index}`}>
      {index > 0 && ', '}
      {describe(source)}
    </Fragment>
  ))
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
      This conversation read content from outside Agnes{sources.length > 0 && ': '}
      {sources}. Changes your administrator allows will wait for you.
    </Note>
  )
}
