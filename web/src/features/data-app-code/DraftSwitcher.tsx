import { Button } from '@keboola/design'
import { ChevronDown } from '@keboola/design/icons'
import { useState } from 'react'
import { OverflowMenu, pluralize, type OverflowMenuItem } from '../../patterns'
import { formatRelative } from '../../patterns/timeFormat'
import type { CodeSession } from './useCodeSession'

export function viewingWho(session: CodeSession): string {
  return session.viewing.kind === 'draft' ? session.viewing.who : ''
}

export function DraftSwitcher({ session }: { session: CodeSession }) {
  const [open, setOpen] = useState(false)
  const { viewing, draftRefs, summaries, mainAhead, onDraft } = session
  const mineLabel = session.foreignDraft
    ? `${session.foreignDraft}'s draft`
    : onDraft
      ? 'Your draft'
      : 'Live'
  const unpublished = session.mineChanges.data?.files.length ?? 0
  const others = draftRefs.filter((draft) => !draft.mine)
  const items: OverflowMenuItem[] = [
    {
      label: mineLabel,
      description: onDraft
        ? `${session.slug}${unpublished ? ` · ${unpublished} unpublished` : ''}`
        : undefined,
      onSelect: () => session.setViewing({ kind: 'mine' }),
    },
    ...others.map((draft): OverflowMenuItem => {
      const summary = summaries[draft.slug]
      const facts = [
        draft.slug,
        summary?.files != null ? pluralize(summary.files, 'changed file') : null,
        summary?.at ? formatRelative(summary.at) : null,
        'read-only',
      ].filter(Boolean)
      return {
        label: `${draft.who}'s draft`,
        description: facts.join(' · '),
        onSelect: () => session.setViewing({ kind: 'draft', slug: draft.slug, who: draft.who }),
      }
    }),
    ...(onDraft
      ? [
          {
            label: 'Live',
            description: session.liveDeployed ? 'read-only' : 'not deployed yet',
            disabled: !session.liveDeployed,
            disabledReason: session.liveDeployed
              ? undefined
              : 'Nothing is live yet: this app has not been deployed.',
            onSelect: () => session.setViewing({ kind: 'live' }),
          } satisfies OverflowMenuItem,
        ]
      : []),
    ...(mainAhead
      ? [
          {
            label: 'Main',
            description: 'ahead of live · read-only',
            onSelect: () => session.setViewing({ kind: 'main' }),
          } satisfies OverflowMenuItem,
        ]
      : []),
  ]
  const current =
    viewing.kind === 'mine'
      ? `${mineLabel}`
      : viewing.kind === 'draft'
        ? `${viewing.who}'s draft · read-only`
        : viewing.kind === 'live'
          ? 'Live · read-only'
          : 'Main · read-only'
  if (items.length < 2) return <span className="tw:px-1 tw:text-sm tw:font-medium">{current}</span>
  return (
    <OverflowMenu
      label="Switch between drafts"
      align="start"
      items={items}
      open={open}
      onOpenChange={(next) => {
        setOpen(next)
        session.loadSummaries(next || session.viewing.kind === 'draft')
      }}
      trigger={
        <Button variant="secondary" size="small" aria-label="Switch between drafts">
          {current}
          <ChevronDown aria-hidden size={14} />
        </Button>
      }
    />
  )
}
