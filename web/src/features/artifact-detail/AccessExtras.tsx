import { Button } from '@keboola/design'
import { useCallback, useEffect, useMemo, useState } from 'react'
import type { ExtraSave, PeopleEditor } from '../share-dialog/ShareDialog'
import type { ArtifactDetail, ArtifactDetailApi } from './api'
import { GuestsSection } from './GuestsSection'
import { LinkReach } from './LinkReach'
import { PeopleGrants } from './PeopleGrants'

export interface AccessExtrasProps {
  client: ArtifactDetailApi
  artifact: ArtifactDetail
  brand: string
  publicLinks: boolean
  people: PeopleEditor
  onDirtyChange: (dirty: boolean) => void
  onCommentSettings?: () => void
  guests?: boolean
  onGuestDraftChange?: (dirty: boolean) => void
}

export function AccessExtras({
  client,
  artifact,
  brand,
  publicLinks,
  people,
  onDirtyChange,
  onCommentSettings,
  guests = false,
  onGuestDraftChange,
}: AccessExtrasProps) {
  const [guestDraft, setGuestDraft] = useState(false)
  const reportGuestDraft = useCallback(
    (dirty: boolean) => {
      setGuestDraft(dirty)
      onGuestDraftChange?.(dirty)
    },
    [onGuestDraftChange],
  )
  useEffect(() => () => onDirtyChange(false), [onDirtyChange])
  const { registerSave } = people
  const registerLink = useMemo(
    () => (entry: ExtraSave | null) => registerSave('link', entry),
    [registerSave],
  )
  return (
    <div className="tw:flex tw:flex-col tw:text-sm" style={{ gap: 20, marginTop: 20 }}>
      <PeopleGrants client={client} editor={people} />
      <LinkReach
        client={client}
        artifact={artifact}
        brand={brand}
        publicLinks={publicLinks}
        onDirtyChange={onDirtyChange}
        register={registerLink}
      />
      {onCommentSettings && (
        <div className="tw:flex tw:items-center tw:justify-between tw:gap-3">
          <span className="tw:text-muted-foreground">
            {artifact.comments_open
              ? 'Anyone who can open it can comment.'
              : 'Only Commenters and Editors can comment.'}
          </span>
          <Button
            variant="invisible"
            size="small"
            disabled={people.dirty || guestDraft}
            disabledReason={
              people.dirty
                ? 'Save or undo your changes first.'
                : guestDraft
                  ? 'Send or clear the guest invitation first.'
                  : undefined
            }
            onClick={onCommentSettings}
          >
            Comment settings
          </Button>
        </div>
      )}
      {guests && (
        <GuestsSection client={client} artifactId={artifact.id} onDirtyChange={reportGuestDraft} />
      )}
    </div>
  )
}
