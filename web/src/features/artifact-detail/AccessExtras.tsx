import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useCallback, useEffect, useState } from 'react'
import { Note, StateView } from '../../patterns'
import { CommentRules } from './CommentRules'
import { KEYS, type ArtifactDetail, type ArtifactDetailApi } from './api'
import { LinkReach } from './LinkReach'
import { PeopleGrants } from './PeopleGrants'

export interface AccessExtrasProps {
  client: ArtifactDetailApi
  artifact: ArtifactDetail
  brand: string
  publicLinks: boolean
  onDirtyChange: (dirty: boolean) => void
}

type Panel = 'people' | 'link' | 'rules'

export function AccessExtras({
  client,
  artifact,
  brand,
  publicLinks,
  onDirtyChange,
}: AccessExtrasProps) {
  const state = useQuery({
    queryKey: KEYS.share(artifact.id),
    queryFn: () => client.shareState(artifact.id),
  })
  const [dirty, setDirty] = useState<Record<Panel, boolean>>({
    people: false,
    link: false,
    rules: false,
  })
  const mark = useCallback(
    (panel: Panel) => (next: boolean) =>
      setDirty((current) => (current[panel] === next ? current : { ...current, [panel]: next })),
    [],
  )
  const [onPeople, onLink, onRules] = [mark('people'), mark('link'), mark('rules')]
  const anyDirty = dirty.people || dirty.link || dirty.rules
  useEffect(() => onDirtyChange(anyDirty), [anyDirty, onDirtyChange])
  return (
    <div className="tw:flex tw:flex-col tw:text-sm" style={{ gap: 20, marginTop: 16 }}>
      <p className="tw:m-0 tw:text-muted-foreground">
        Groups, people, link access and comment rules are saved separately. Save each section you
        change.
      </p>
      {state.data ? (
        <PeopleGrants
          client={client}
          artifactId={artifact.id}
          state={state.data}
          onDirtyChange={onPeople}
        />
      ) : state.isError ? (
        <Note tone="danger" role="alert">
          <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
            Could not load the people with access: {state.error.message}
            <Button variant="secondary" size="small" onClick={() => void state.refetch()}>
              Try again
            </Button>
          </span>
        </Note>
      ) : (
        <StateView state="loading" message="Loading people…" />
      )}
      <LinkReach
        client={client}
        artifact={artifact}
        brand={brand}
        publicLinks={publicLinks}
        onDirtyChange={onLink}
      />
      <CommentRules client={client} artifact={artifact} onDirtyChange={onRules} />
    </div>
  )
}
