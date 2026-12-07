import { Button } from '@keboola/design'
import { useState } from 'react'
import {
  ActivityList,
  ConfirmAction,
  StateView,
  Timestamp,
  pluralize,
  type ActivityItem,
  type ActivityRowItem,
  Note,
  activityText,
} from '../../patterns'
import { humanError } from '../../api/errorMessages'
import type { CodeFileChange } from './api'
import { CompareSelect } from './CompareSelect'
import type { CodeSession } from './useCodeSession'
import { useBrand } from '../../brand'

const STATUS_WORD: Record<CodeFileChange['status'], string> = {
  A: 'Added',
  M: 'Changed',
  D: 'Removed',
  R: 'Renamed',
}

function context(change: CodeFileChange): string {
  const parts: string[] = []
  if (change.old_path) parts.push(`from ${change.old_path}`)
  if (!change.binary) parts.push(`+${change.added} −${change.removed}`)
  if (change.authors.length) parts.push(change.authors.join(', '))
  return parts.join(' · ')
}

export function ChangesView({
  session,
  isDraft,
  onOpenFile,
}: {
  session: CodeSession
  isDraft: boolean
  onOpenFile: (path: string) => void
}) {
  const brand = useBrand()
  const [reverting, setReverting] = useState<string | null>(null)
  const changes = session.reviewRange ? session.rangeChanges : session.viewChanges
  if (changes.isPending)
    return <StateView state="loading" size="inline" message="Loading the changes" />
  if (changes.isError)
    return (
      <StateView
        state="failed"
        size="inline"
        message={humanError(changes.error)}
        action={<Button onClick={() => void changes.refetch()}>Try again</Button>}
      />
    )
  const { files, commits } = changes.data
  const { viewing, compare } = session
  const mineSlug = session.draftRefs.find((draft) => draft.mine)?.slug
  const againstMine =
    viewing.kind === 'draft' &&
    session.onDraft &&
    mineSlug !== undefined &&
    compare.ref === mineSlug
  const defaultCompare = compare.ref === ''
  const since = session.reviewRange
    ? `in ${brand.full}'s last turn`
    : viewing.kind === 'mine' && defaultCompare
      ? isDraft
        ? 'since the draft started'
        : 'since the last deploy'
      : `compared with ${compare.label}`
  const both = new Set<string>()
  if (againstMine && session.theirChanges.data) {
    const mine = new Set(session.mineChanges.data?.files.map((file) => file.path))
    for (const file of session.theirChanges.data.files) if (mine.has(file.path)) both.add(file.path)
  }
  const heading =
    againstMine && viewing.kind === 'draft'
      ? `${pluralize(files.length, 'file')} differ between your draft and ${viewing.who}'s draft`
      : `${pluralize(files.length, 'file')} changed ${since}`
  if (files.length === 0)
    return (
      <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-4">
        <CompareSelect session={session} />
        <StateView state="empty" size="inline" message={`No files changed ${since}.`} />
      </div>
    )
  const canRevert =
    session.editable &&
    !session.reviewRange &&
    defaultCompare &&
    Boolean(session.tree.data?.base_sha)
  const items: ActivityItem[] = files.map((change) => ({
    id: change.path,
    tone: 'unpublished',
    title: change.path,
    tag: both.has(change.path) ? 'Changed in both drafts' : STATUS_WORD[change.status],
    context: both.has(change.path)
      ? [STATUS_WORD[change.status], context(change)].filter(Boolean).join(' · ')
      : context(change),
    onOpen: () => {
      session.open(change.path)
      onOpenFile(change.path)
    },
    actions:
      canRevert && (change.status === 'M' || change.status === 'D')
        ? [
            {
              label: 'Revert',
              ariaLabel: `Revert ${change.path}`,
              onClick: () => setReverting(change.path),
            },
          ]
        : undefined,
  }))
  return (
    <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-4">
      <div className="tw:flex tw:flex-wrap tw:items-center tw:justify-between tw:gap-2">
        <h3 className="tw:m-0 tw:text-sm tw:font-medium">{heading}</h3>
        <CompareSelect session={session} />
        {session.reviewRange ? (
          <Button variant="secondary" size="small" onClick={() => session.setReviewRange(null)}>
            Show all changes
          </Button>
        ) : null}
      </div>
      {both.size > 0 ? (
        <Note tone="warn">
          Whoever publishes second updates their draft first and decides the lines you both changed.
        </Note>
      ) : null}
      <ActivityList
        search={{ text: activityText, noun: { one: 'file', other: 'files' } }}
        label="Changed files"
        layout="table"
        items={items}
      />
      {commits.length ? (
        <ActivityList
          search={{ text: activityText, noun: { one: 'save', other: 'saves' } }}
          label="Saves"
          layout="compact"
          items={commits.map((commit): ActivityRowItem => ({
            id: commit.sha,
            tone: 'unpublished',
            title: commit.message,
            context: commit.agent ? brand.full : commit.author_name,
            detail: <Timestamp value={commit.at} />,
          }))}
        />
      ) : null}
      <ConfirmAction
        open={reverting !== null}
        title={`Revert ${reverting ?? ''}?`}
        body="The file goes back to the live version this draft builds on, from when it started or was last updated from live. Your edits to it are lost."
        confirmLabel="Revert file"
        busy={session.saving}
        onCancel={() => setReverting(null)}
        onConfirm={() => {
          if (reverting) void session.revertFile(reverting).then(() => setReverting(null))
        }}
      />
    </div>
  )
}
