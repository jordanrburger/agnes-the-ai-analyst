import { Button, SearchInput } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { DialogShell, QUICK_FILTER_THRESHOLD, StateView, matchesAllTerms } from '../../patterns'
import { formatTimestamp } from '../../patterns'
import type { SessionRow } from './api'
import type { UploadRow } from './attachments'
import { requestErrorCopy } from './errorCopy'
import type { ComposerAttachments } from './useComposerAttachments'
import { ConversionMark } from './ConversionMark'
import type { UploadsApi } from './uploadsApi'

const originOf = (row: UploadRow, sessions: readonly SessionRow[]) => {
  const title = sessions.find((s) => s.id === row.owner_chat_id)?.title
  return title ? `"${title}"` : 'another conversation'
}

const metaOf = (row: UploadRow, chatId: string | null, sessions: readonly SessionRow[]) => {
  if (chatId && row.visible_chat_ids.includes(chatId))
    return 'Already available in this conversation'
  const when = row.created_at ? formatTimestamp(row.created_at) : ''
  return `From ${originOf(row, sessions)}${when ? ` · ${when}` : ''}`
}

export const PreviousUploadsDialog = ({
  uploads,
  attachments,
  chatId,
  sessions,
  brand,
  onClose,
}: {
  uploads: UploadsApi
  attachments: ComposerAttachments
  chatId: string | null
  sessions: readonly SessionRow[]
  brand: string
  onClose: () => void
}) => {
  const list = useQuery({
    queryKey: ['chat', 'uploads'],
    queryFn: () => uploads.list(),
    gcTime: 0,
    meta: { errorShownInline: true },
  })
  const [attaching, setAttaching] = useState<string | null>(null)
  const [error, setError] = useState('')
  const [filter, setFilter] = useState('')
  const all = list.data ?? []
  const rows = all.filter((row) => matchesAllTerms([row.filename, originOf(row, sessions)], filter))

  const use = async (row: UploadRow) => {
    setError('')
    setAttaching(row.id)
    try {
      const outcome = await attachments.attachExisting(row)
      if (outcome !== 'full') onClose()
    } catch (failure: unknown) {
      setError(requestErrorCopy(brand, failure, 'Could not attach that file.').text)
    } finally {
      setAttaching(null)
    }
  }

  const loadError = list.isError
    ? requestErrorCopy(brand, list.error, 'Could not load your previous uploads.').text
    : ''

  return (
    <DialogShell
      open
      title="Choose from previous uploads"
      onDismiss={onClose}
      error={error || loadError}
      body="Files you've uploaded in your other conversations. Picking one makes it available here too — it stays available in the conversation it came from as well."
      actions={
        <Button type="button" variant="secondary" onClick={onClose}>
          Close
        </Button>
      }
    >
      {all.length > QUICK_FILTER_THRESHOLD && (
        <SearchInput
          aria-label="Filter previous uploads"
          placeholder="Filter by file or conversation"
          value={filter}
          disableDebounce
          onValueChange={setFilter}
        />
      )}
      {list.isPending && <StateView state="loading" message="Loading…" />}
      {list.isSuccess && all.length > 0 && rows.length === 0 && <p>No uploads match that.</p>}
      {list.isSuccess && all.length === 0 && (
        <p>
          No uploads from other conversations yet. Use "Data file" or "Image / Document" instead.
        </p>
      )}
      <ul className="tw:flex tw:flex-col tw:gap-2">
        {rows.map((row) => {
          const already = chatId !== null && row.visible_chat_ids.includes(chatId)
          return (
            <li key={row.id} className="tw:flex tw:items-center tw:justify-between tw:gap-3">
              <span className="tw:flex tw:min-w-0 tw:flex-col">
                <span className="tw:flex tw:items-center tw:gap-2">
                  <span className="tw:truncate" title={row.filename}>
                    {row.filename}
                  </span>
                  <ConversionMark status={row.conversion} />
                </span>
                <span className="tw:text-xs tw:text-muted-foreground">
                  {metaOf(row, chatId, sessions)}
                </span>
              </span>
              <Button
                type="button"
                variant="secondary"
                disabled={attaching !== null}
                disabledReason={already ? 'Already attached to this chat.' : undefined}
                onClick={() => void use(row)}
              >
                {already ? 'Already here' : attaching === row.id ? 'Attaching…' : 'Use here'}
              </Button>
            </li>
          )
        })}
      </ul>
    </DialogShell>
  )
}
