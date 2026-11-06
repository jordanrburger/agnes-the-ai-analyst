import { useCallback, useEffect, useMemo, useState } from 'react'
import type { PeopleEditor } from '../share-dialog/ShareDialog'
import { CommentRules } from './CommentRules'
import type { ArtifactDetail, ArtifactDetailApi } from './api'
import { LinkReach } from './LinkReach'
import { PeopleGrants } from './PeopleGrants'

export interface AccessExtrasProps {
  client: ArtifactDetailApi
  artifact: ArtifactDetail
  brand: string
  publicLinks: boolean
  people: PeopleEditor
  onDirtyChange: (dirty: boolean) => void
}

type Panel = 'link' | 'rules'

export function AccessExtras({
  client,
  artifact,
  brand,
  publicLinks,
  people,
  onDirtyChange,
}: AccessExtrasProps) {
  const [dirty, setDirty] = useState<Record<Panel, boolean>>({ link: false, rules: false })
  const mark = useCallback(
    (panel: Panel) => (next: boolean) =>
      setDirty((current) => (current[panel] === next ? current : { ...current, [panel]: next })),
    [],
  )
  const [onLink, onRules] = [mark('link'), mark('rules')]
  const anyDirty = dirty.link || dirty.rules
  useEffect(() => onDirtyChange(anyDirty), [anyDirty, onDirtyChange])
  const { registerSave } = people
  const [registerLink, registerRules] = useMemo(
    () =>
      (['link', 'rules'] as const).map(
        (panel) => (save: (() => Promise<boolean>) | null) => registerSave(panel, save),
      ),
    [registerSave],
  )
  return (
    <div className="tw:flex tw:flex-col tw:text-sm" style={{ gap: 20, marginTop: 16 }}>
      <PeopleGrants client={client} editor={people} />
      <LinkReach
        client={client}
        artifact={artifact}
        brand={brand}
        publicLinks={publicLinks}
        onDirtyChange={onLink}
        register={registerLink}
      />
      <CommentRules
        client={client}
        artifact={artifact}
        onDirtyChange={onRules}
        register={registerRules}
      />
    </div>
  )
}
