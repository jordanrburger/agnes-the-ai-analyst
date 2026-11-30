import { useState } from 'react'
import { Note, Timestamp } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import type { OutsideContentState, OutsideSource } from './model'

const KIND_WORDS: Readonly<Record<string, string>> = {
  web: 'Web page',
  mail: 'Email',
  search: 'Web search',
  connector: 'Connector',
  bash: 'Command',
  unknown: 'Unclassified source',
  unclassified: 'Unclassified source',
  cap: 'Earlier read',
}

const SCROLL_AFTER = 8

const SourceLine = ({ source }: { source: OutsideSource }) => {
  const kind = KIND_WORDS[source.kind] ?? 'Outside source'
  const label = source.label && source.label !== source.kind ? source.label : null
  return (
    <div>
      {kind}
      {label && ` · ${label}`}
      {source.firstSeenAt && (
        <>
          {' · '}
          <Timestamp value={source.firstSeenAt} />
        </>
      )}
    </div>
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
  const count = state.sources.length
  return (
    <Note
      tone="warn"
      role="status"
      heading="This conversation read content from outside Agnes"
      details={
        count > 0
          ? {
              summary: `What it read: ${pluralize(count, 'source')}`,
              body: (
                <div
                  className="tw:max-h-48 tw:overflow-y-auto"
                  role="region"
                  aria-label="Sources this conversation read"
                  tabIndex={count > SCROLL_AFTER ? 0 : undefined}
                >
                  {state.sources.map((source, index) => (
                    <SourceLine key={`${source.kind}:${source.label}:${index}`} source={source} />
                  ))}
                </div>
              ),
            }
          : undefined
      }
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
      Changes your administrator allows will wait for your approval until you check the content.
    </Note>
  )
}
