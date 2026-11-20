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
} from '../../patterns'
import { humanError } from '../../api/errorMessages'
import type { CodeFileChange } from './api'
import type { CodeSession } from './useCodeSession'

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
  const [reverting, setReverting] = useState<string | null>(null)
  const changes = session.reviewRange ? session.rangeChanges : session.changes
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
  const since = session.reviewRange
    ? "in Agnes's last turn"
    : isDraft
      ? 'since the draft started'
      : 'since the last deploy'
  if (files.length === 0)
    return <StateView state="empty" size="inline" message={`No files changed ${since}.`} />
  const canRevert = session.editable && !session.reviewRange && Boolean(session.tree.data?.base_sha)
  const items: ActivityItem[] = files.map((change) => ({
    id: change.path,
    tone: 'unpublished',
    title: change.path,
    tag: STATUS_WORD[change.status],
    context: context(change),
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
        <h3 className="tw:m-0 tw:text-sm tw:font-medium">
          {pluralize(files.length, 'file')} changed {since}
        </h3>
        {session.reviewRange ? (
          <Button variant="secondary" size="small" onClick={() => session.setReviewRange(null)}>
            Show all changes
          </Button>
        ) : null}
      </div>
      <ActivityList label="Changed files" layout="table" items={items} />
      {commits.length ? (
        <ActivityList
          label="Saves"
          layout="compact"
          items={commits.map((commit): ActivityRowItem => ({
            id: commit.sha,
            tone: 'unpublished',
            title: commit.message,
            context: commit.agent ? 'Agnes' : commit.author_name,
            detail: <Timestamp value={commit.at} />,
          }))}
        />
      ) : null}
      <ConfirmAction
        open={reverting !== null}
        title={`Revert ${reverting ?? ''}?`}
        body="The file goes back to how it was when the draft started. Your edits to it are lost."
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
