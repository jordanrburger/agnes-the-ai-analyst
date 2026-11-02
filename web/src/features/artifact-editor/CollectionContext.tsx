import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { AppLink, GroupHeading, ListRow, Note } from '../../patterns'
import { KEYS, type CollectionItem, type EditorApi } from './api'
import type { SwitchResult } from './pages'

export interface Listing {
  data: readonly CollectionItem[]
  partial: boolean
}

export function readerHref(item: CollectionItem): { href: string; external: boolean } {
  return item.url
    ? { href: item.url, external: true }
    : { href: `/artifacts/${encodeURIComponent(item.id)}`, external: false }
}

export function useCollectionContext(api: EditorApi, artifactId: string | null, enabled: boolean) {
  const members = useQuery({
    queryKey: KEYS.members(artifactId ?? ''),
    queryFn: () => api.collectionMembers(artifactId ?? ''),
    enabled: enabled && artifactId !== null,
    retry: false,
    staleTime: 60_000,
  })
  const memberships = useQuery({
    queryKey: KEYS.memberships(artifactId ?? ''),
    queryFn: () => api.collections(artifactId ?? ''),
    enabled: enabled && artifactId !== null,
    retry: false,
    staleTime: 60_000,
  })
  const isCollection = members.isSuccess
  const homeMode = useQuery({
    queryKey: KEYS.homeMode(artifactId ?? ''),
    queryFn: () => api.homeMode(artifactId ?? ''),
    enabled: enabled && artifactId !== null && isCollection,
    retry: false,
    staleTime: 60_000,
  })
  return {
    members: members.data ?? null,
    memberships: memberships.data ?? null,
    homeMode: homeMode.data ?? null,
  }
}

export function showsIndexNote(input: {
  pageId: string | null
  readerOn: boolean
  isCollection: boolean
  homeMode: string | null
}): boolean {
  return input.pageId === null && input.readerOn && input.isCollection && input.homeMode === 'index'
}

export function hasCollectionContext(input: {
  members: Listing | null
  memberships: Listing | null
}): boolean {
  return input.members !== null || (input.memberships?.data.length ?? 0) > 0
}

export function CollectionContext({
  members,
  memberships,
  busy,
  onEdit,
}: {
  members: Listing | null
  memberships: Listing | null
  busy: boolean
  onEdit: (artifactId: string) => Promise<SwitchResult>
}) {
  const [problem, setProblem] = useState<string | null>(null)
  const edit = async (item: CollectionItem) => {
    setProblem(null)
    const result = await onEdit(item.id)
    if (!result.ok) setProblem(`${item.title}: ${result.message}`)
  }
  const belongs = memberships?.data ?? []
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      {members && (
        <>
          <GroupHeading label="Members of this collection" count={members.data.length} />
          {members.data.length === 0 && (
            <Note tone="neutral">You can see no members of this collection yet.</Note>
          )}
          {members.data.map((item) => {
            const link = readerHref(item)
            return (
              <ListRow
                key={item.id}
                interactive={false}
                title={item.title}
                sub={item.group_label ?? undefined}
                action={
                  <span style={{ display: 'flex', gap: 8 }}>
                    <Button asChild variant="secondary" size="small">
                      <AppLink
                        href={link.href}
                        {...(link.external ? { target: '_blank', rel: 'noopener noreferrer' } : {})}
                      >
                        Open
                      </AppLink>
                    </Button>
                    {item.can_edit && (
                      <Button
                        type="button"
                        variant="secondary"
                        size="small"
                        disabled={busy}
                        onClick={() => void edit(item)}
                      >
                        Edit
                      </Button>
                    )}
                  </span>
                }
              />
            )
          })}
          {members.partial && <Note tone="neutral">Some members are hidden from you.</Note>}
        </>
      )}
      {belongs.length > 0 && (
        <>
          <GroupHeading label="Part of" count={belongs.length} />
          {belongs.map((item) => (
            <ListRow
              key={item.id}
              href={`/artifacts/${encodeURIComponent(item.id)}`}
              title={item.title}
            />
          ))}
          {memberships?.partial && (
            <Note tone="neutral">Some collections are hidden from you.</Note>
          )}
        </>
      )}
      {problem && <Note tone="warn">{problem}</Note>}
    </div>
  )
}
