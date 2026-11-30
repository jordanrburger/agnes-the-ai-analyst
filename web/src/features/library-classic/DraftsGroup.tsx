import { useState } from 'react'
import {
  AppLink,
  ConfirmAction,
  IndexSection,
  KindTile,
  RowActions,
  type Column,
} from '../../patterns'
import {
  discardDraft,
  DRAFT_LABELS,
  readDrafts,
  savedWhen,
  type Draft,
  type DraftKind,
} from './drafts'

const TILE: Record<DraftKind, 'skill' | 'plugins'> = {
  skill: 'skill',
  plugin: 'plugins',
}

const TONE: Record<DraftKind, string> = { skill: 'skill', plugin: 'plugin' }

function draftMeta(draft: Draft): string {
  const bundle = draft.kind === 'plugin' ? ' · bundle not saved, attach it again to publish' : ''
  return `${DRAFT_LABELS[draft.kind]} · edited ${savedWhen(draft.savedAt)} · this browser only${bundle}`
}

const COLUMNS: Column<Draft>[] = [
  {
    id: 'name',
    header: 'Name',
    className: 'tw:w-full',
    cell: (draft) => (
      <div className="tw:flex tw:min-w-0 tw:items-center tw:gap-3">
        <KindTile kind={TILE[draft.kind]} tone={TONE[draft.kind]} size={32} />
        <span className="tw:flex tw:min-w-0 tw:flex-col">
          <AppLink
            href={`/skills?type=${draft.kind}`}
            className="tw:truncate tw:font-semibold tw:text-foreground tw:no-underline"
            title={draft.name || `Untitled ${DRAFT_LABELS[draft.kind].toLowerCase()}`}
            data-card-title=""
          >
            {draft.name || `Untitled ${DRAFT_LABELS[draft.kind].toLowerCase()}`}
          </AppLink>
          <span
            className="tw:truncate tw:text-xs tw:text-muted-foreground"
            title={draftMeta(draft)}
          >
            {draftMeta(draft)}
          </span>
        </span>
      </div>
    ),
  },
]

export interface DraftsGroupProps {
  userId: string
}

export function DraftsGroup({ userId }: DraftsGroupProps) {
  const [version, setVersion] = useState(0)
  const [discarding, setDiscarding] = useState<Draft | null>(null)
  const drafts = readDrafts(userId)
  if (drafts.length === 0 && discarding === null) return null
  const label = discarding
    ? discarding.name
      ? `${DRAFT_LABELS[discarding.kind]} draft “${discarding.name}”`
      : `Untitled ${DRAFT_LABELS[discarding.kind].toLowerCase()} draft`
    : ''
  return (
    <>
      <IndexSection
        key={version}
        title="Unfinished drafts"
        meta="Saved in this browser only, not yet in your Library"
        query={{ data: drafts, isPending: false, isError: false }}
        body={{
          columns: COLUMNS,
          rowKey: (draft) => draft.kind,
          rowActions: (draft) => (
            <RowActions
              actions={[
                { label: 'Continue', href: `/skills?type=${draft.kind}` },
                {
                  label: 'Discard',
                  tone: 'danger',
                  ariaLabel: `Discard draft ${draft.name || draft.kind}`,
                  onClick: () => setDiscarding(draft),
                },
              ]}
            />
          ),
          messages: { loading: 'Loading drafts', empty: '' },
        }}
      />
      <ConfirmAction
        open={discarding !== null}
        title="Discard this draft?"
        body={`${label}. It is saved in this browser only, so discarding it cannot be undone.`}
        confirmLabel="Discard draft"
        busy={false}
        onCancel={() => setDiscarding(null)}
        onConfirm={() => {
          if (discarding) discardDraft(userId, discarding.kind)
          setDiscarding(null)
          setVersion((n) => n + 1)
        }}
      />
    </>
  )
}
