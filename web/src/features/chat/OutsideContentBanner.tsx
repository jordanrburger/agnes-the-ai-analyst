import { useEffect, useRef, useState } from 'react'
import { Note, Timestamp } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import type { OutsideContentState, OutsideSource } from './model'
import { useBrand } from '../../brand'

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

const SOURCE_LIST_BOX = { maxHeight: '12rem', overflowY: 'auto' } as const

const SourceList = ({ sources }: { sources: readonly OutsideSource[] }) => {
  const ref = useRef<HTMLDivElement>(null)
  const [scrollable, setScrollable] = useState(false)
  useEffect(() => {
    const el = ref.current
    if (!el) return undefined
    const check = () => setScrollable(el.scrollHeight > el.clientHeight + 1)
    check()
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(check)
    observer?.observe(el)
    return () => observer?.disconnect()
  }, [sources])
  return (
    <div
      ref={ref}
      style={SOURCE_LIST_BOX}
      role="region"
      aria-label="Sources this conversation read"
      tabIndex={scrollable ? 0 : undefined}
    >
      {sources.map((source, index) => (
        <SourceLine key={`${source.kind}:${source.label}:${index}`} source={source} />
      ))}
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
  const brand = useBrand()
  const [busy, setBusy] = useState(false)
  if (!state.tainted) return null
  const count = state.sources.length
  return (
    <Note
      tone="warn"
      role="status"
      heading={`This conversation read content from outside ${brand.full}`}
      details={
        count > 0
          ? {
              summary: `What it read: ${pluralize(count, 'source')}`,
              body: <SourceList sources={state.sources} />,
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
