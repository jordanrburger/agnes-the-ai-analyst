import { Badge } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { CodeBlock, ConfirmAction, Note, RowActions, StateView, Timestamp } from '../../patterns'
import { BuilderItem, BuilderSection } from '../../patterns/BuilderShell'
import { toast } from '../../patterns/toast'
import {
  HISTORY_SHOWN,
  SOURCE_WORDS,
  authorWords,
  followNote,
  historyError,
  historyHidden,
  historySummary,
  instructionHistoryApi,
  previewLine,
  type Revision,
} from './instructionHistory'
import { useSectionLink } from '../agent-settings/sectionLink'

export interface InstructionHistorySectionProps {
  api: ApiClient
  agentId: string
  slug: string | null
  instructions: string
  dirty: boolean
  number: number
  onRestored: (text: string) => void
}

export function InstructionHistorySection({
  api,
  agentId,
  slug,
  instructions,
  dirty,
  number,
  onRestored,
}: InstructionHistorySectionProps) {
  const link = useSectionLink('instruction-history')
  const client = useMemo(() => instructionHistoryApi(api), [api])
  const [saved, setSaved] = useState(instructions)
  const [shown, setShown] = useState<Readonly<Record<string, string | null>>>({})
  if (!dirty && instructions !== saved) {
    setSaved(instructions)
    setShown({})
  }
  const history = useQuery({
    queryKey: ['agent-builder', 'instruction-history', agentId, saved],
    queryFn: () => client.list(agentId),
    retry: false,
  })
  const [restoring, setRestoring] = useState<string | null>(null)
  const [confirming, setConfirming] = useState<Revision | null>(null)
  const [error, setError] = useState<string | null>(null)

  if (history.error && historyHidden(history.error)) return null
  const data = history.isPending ? undefined : (history.data ?? null)

  const toggle = (revision: Revision) => {
    if (revision.id in shown) {
      setShown(({ [revision.id]: _gone, ...rest }) => rest)
      return
    }
    setShown((now) => ({ ...now, [revision.id]: null }))
    client
      .text(agentId, revision.id)
      .then((text) => setShown((now) => ({ ...now, [revision.id]: text || ' ' })))
      .catch((failure: unknown) => {
        setShown(({ [revision.id]: _gone, ...rest }) => rest)
        setError(historyError(failure))
      })
  }

  const askRestore = (revision: Revision) => {
    if (dirty) {
      setError('Save or discard your changes first, then restore.')
      return
    }
    setError(null)
    setConfirming(revision)
  }

  const restore = () => {
    const revision = confirming
    if (!revision) return
    setConfirming(null)
    setRestoring(revision.id)
    client
      .restore(agentId, revision.id)
      .then((text) => {
        toast.success('Restored. The agent follows this version from its next conversation.')
        onRestored(text)
        return history.refetch()
      })
      .catch((failure: unknown) => setError(historyError(failure)))
      .finally(() => setRestoring(null))
  }

  const row = (revision: Revision) => {
    const text = shown[revision.id]
    const inline = data?.instructions_follow === 'inline'
    return (
      <BuilderItem
        key={revision.id}
        title={
          <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
            <span>
              {SOURCE_WORDS[revision.source]} · <Timestamp value={revision.created_at} />
            </span>
            {revision.current && <Badge color="blue-inverse">Current</Badge>}
          </span>
        }
        actions={
          <RowActions
            actions={[
              {
                label: revision.id in shown ? 'Hide' : 'View',
                onClick: () => toggle(revision),
              },
              ...(!revision.current && inline
                ? [
                    {
                      label: restoring === revision.id ? 'Restoring…' : 'Restore',
                      disabled: restoring !== null,
                      onClick: () => askRestore(revision),
                    },
                  ]
                : []),
            ]}
          />
        }
      >
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{authorWords(revision)}</p>
        {typeof text === 'string' ? (
          <CodeBlock code={text} label="Instructions in this version" wrap />
        ) : (
          <p className="tw:m-0 tw:truncate tw:text-sm" title={previewLine(revision)}>
            {previewLine(revision)}
          </p>
        )}
      </BuilderItem>
    )
  }

  const body = () => {
    if (data === undefined) return <StateView state="loading" message="Loading…" />
    if (data === null)
      return (
        <Note tone="danger" role="alert">
          {historyError(history.error)}
        </Note>
      )
    const note = followNote(data.instructions_follow)
    return (
      <>
        {note && <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{note}</p>}
        {data.data.length ? (
          data.data.map(row)
        ) : (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            No versions yet. Each time its instructions change, the earlier version is kept here.
          </p>
        )}
        {data.has_more && (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            The latest {HISTORY_SHOWN} versions are shown. List older ones with{' '}
            <code>agnes agent revisions list {slug ?? ''}</code>.
          </p>
        )}
      </>
    )
  }

  return (
    <BuilderSection
      {...link}
      number={number}
      title="Instruction history"
      summary={historySummary(data)}
    >
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Every change to its instructions is kept. Restore an earlier version; the restore is saved
        as a new version too.
      </p>
      {body()}
      {error && (
        <Note tone="danger" role="alert">
          {error}
        </Note>
      )}
      <ConfirmAction
        open={confirming !== null}
        tone="primary"
        title="Restore this version?"
        body="The agent follows it from the next conversation it starts. The current version stays in the history."
        confirmLabel="Restore"
        busy={restoring !== null}
        onCancel={() => setConfirming(null)}
        onConfirm={restore}
      />
    </BuilderSection>
  )
}
