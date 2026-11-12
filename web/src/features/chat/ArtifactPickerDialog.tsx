import { Button, SearchInput } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { DialogShell, StateView, formatTimestamp } from '../../patterns'
import { toast } from '../../patterns/toast'
import {
  artifactLabel,
  isStaged,
  itemFromRef,
  MAX_ARTIFACTS,
  isLinkInput,
  pastedRef,
  rowsToShow,
  type StageOutcome,
  type StagedArtifact,
} from './artifactPick'
import { requestErrorCopy } from './errorCopy'
import type { ComposerAttachments } from './useComposerAttachments'
import type { UploadsApi } from './uploadsApi'

const SEARCH_DELAY_MS = 250

const OUTCOME_COPY: Readonly<Record<Exclude<StageOutcome, 'added'>, string>> = {
  duplicate: 'That artifact is already attached.',
  full: `At most ${MAX_ARTIFACTS} artifacts per message — remove one first.`,
  invalid: 'That is not an artifact id or link.',
}

export const ArtifactPickerDialog = ({
  uploads,
  attachments,
  brand,
  onClose,
}: {
  uploads: UploadsApi
  attachments: ComposerAttachments
  brand: string
  onClose: () => void
}) => {
  const [text, setText] = useState('')
  const [query, setQuery] = useState('')
  const [error, setError] = useState('')
  const pasted = pastedRef(text)
  const link = pasted !== null && isLinkInput(text)

  useEffect(() => {
    if (link) return
    const timer = setTimeout(() => setQuery(text.trim()), SEARCH_DELAY_MS)
    return () => clearTimeout(timer)
  }, [text, link])

  const page = useQuery({
    queryKey: ['chat', 'artifact-picker', query],
    queryFn: () => uploads.artifacts(query),
    gcTime: 0,
    placeholderData: (previous) => previous,
    meta: { errorShownInline: true },
  })
  const loaded = page.data?.data ?? []
  const rows = rowsToShow(loaded, query, link ? '' : text)

  const stage = (item: StagedArtifact) => {
    const outcome = attachments.stage(item)
    if (outcome === 'added') {
      toast.success(`${artifactLabel(item)} will go with your next message.`)
      onClose()
      return
    }
    if (outcome === 'invalid') setError(OUTCOME_COPY.invalid)
    else toast.warning(OUTCOME_COPY[outcome])
  }

  const attachPasted = () => {
    if (pasted) stage(itemFromRef(pasted, loaded))
  }

  const loadError = page.isError
    ? requestErrorCopy(brand, page.error, 'Could not load your artifacts.').text
    : ''

  return (
    <DialogShell
      open
      title="Attach an artifact"
      onDismiss={onClose}
      initialFocusId="chat-artifact-search"
      error={error || loadError}
      body={`${brand} reads the document with your next message. Up to five per message.`}
      actions={
        <>
          {pasted && (
            <Button type="button" variant="secondary" onClick={attachPasted}>
              Attach the pasted link
            </Button>
          )}
          <Button type="button" variant="secondary" onClick={onClose}>
            Close
          </Button>
        </>
      }
    >
      <SearchInput
        id="chat-artifact-search"
        aria-label="Search by title or owner, or paste an artifact link"
        placeholder="Search artifacts or paste a link"
        value={text}
        disableDebounce
        onValueChange={(next) => {
          setError('')
          setText(next)
        }}
        onKeyDown={(event) => {
          if (event.key === 'Enter' && pasted) {
            event.preventDefault()
            attachPasted()
          }
        }}
      />
      {page.isPending && <StateView state="loading" message="Loading…" />}
      {page.isSuccess && rows.length === 0 && !link && (
        <p>No artifacts you can read match. Paste a link to one you were given instead.</p>
      )}
      <ul className="tw:flex tw:flex-col tw:gap-2">
        {rows.map((row) => {
          const attached = isStaged(attachments.artifacts, row)
          const bits = [
            row.owner_name || row.owner_email || '',
            typeof row.head_version === 'number' ? `v${row.head_version}` : '',
            row.updated_at ? formatTimestamp(row.updated_at) : '',
          ].filter(Boolean)
          return (
            <li key={row.id} className="tw:flex tw:items-center tw:justify-between tw:gap-3">
              <span className="tw:flex tw:min-w-0 tw:flex-col">
                <span className="tw:truncate" title={row.title?.trim() || 'Untitled artifact'}>
                  {row.title?.trim() || 'Untitled artifact'}
                </span>
                <span className="tw:text-xs tw:text-muted-foreground">{bits.join(' · ')}</span>
              </span>
              <Button
                type="button"
                variant="secondary"
                disabledReason={attached ? 'Already attached to this message.' : undefined}
                onClick={() => stage(itemFromRef(row.id, [row]))}
              >
                {attached ? 'Attached' : 'Attach'}
              </Button>
            </li>
          )
        })}
      </ul>
    </DialogShell>
  )
}
