import { useCallback, useEffect, useMemo } from 'react'
import type { ExtraSave, PeopleEditor } from '../share-dialog/ShareDialog'
import type { ArtifactDetail, ArtifactDetailApi } from './api'
import { GuestsSection } from './GuestsSection'
import { LinkReach } from './LinkReach'

export interface AccessExtrasProps {
  client: ArtifactDetailApi
  artifact: ArtifactDetail
  brand: string
  publicLinks: boolean
  people: PeopleEditor
  onDirtyChange: (dirty: boolean) => void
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
  guests = false,
  onGuestDraftChange,
}: AccessExtrasProps) {
  useEffect(() => () => onDirtyChange(false), [onDirtyChange])
  const { registerSave } = people
  const registerLink = useMemo(
    () => (entry: ExtraSave | null) => registerSave('link', entry),
    [registerSave],
  )
  const reportGuestDraft = useCallback(
    (dirty: boolean) => onGuestDraftChange?.(dirty),
    [onGuestDraftChange],
  )
  return (
    <div className="tw:flex tw:flex-col tw:text-sm" style={{ gap: 20, marginTop: 20 }}>
      <LinkReach
        client={client}
        artifact={artifact}
        brand={brand}
        publicLinks={publicLinks}
        onDirtyChange={onDirtyChange}
        register={registerLink}
      />
      {guests && (
        <GuestsSection client={client} artifactId={artifact.id} onDirtyChange={reportGuestDraft} />
      )}
    </div>
  )
}
