import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { GroupHeading, ListRow, ListSearch, Note } from '../../patterns'
import { matchesAllTerms, QUICK_FILTER_THRESHOLD } from '../../patterns/quickFilter'
import { errorCode, KEYS, type CollectionItem, type EditorApi } from './api'
import type { SwitchResult } from './pages'

export interface Listing {
  data: readonly CollectionItem[]
  partial: boolean
}

export function memberLink(item: CollectionItem): { href: string; newTab: boolean } {
  return item.url
    ? { href: item.url, newTab: true }
    : { href: `/artifacts/${encodeURIComponent(item.id)}`, newTab: false }
}

export function useCollectionContext(
  api: EditorApi,
  artifactId: string | null,
  enabled: boolean,
  readerOn: boolean,
) {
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
    enabled: enabled && artifactId !== null && isCollection && readerOn,
    retry: false,
    staleTime: 60_000,
  })
  const failed =
    (members.isError && errorCode(members.error) !== 'not_found') ||
    memberships.isError
  return {
    members: members.data ?? null,
    memberships: memberships.data ?? null,
    homeMode: homeMode.data ?? null,
    failed,
    retry: () => {
      void members.refetch()
      void memberships.refetch()
    },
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
  const [memberTerm, setMemberTerm] = useState('')
  const [partTerm, setPartTerm] = useState('')
  const belongs = memberships?.data ?? []
  const shownMembers = (members?.data ?? []).filter((item) =>
    matchesAllTerms([item.title, item.group_label ?? ''], memberTerm),
  )
  const shownBelongs = belongs.filter((item) => matchesAllTerms(item.title, partTerm))
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      {members && (
        <>
          <GroupHeading label="Members of this collection" count={members.data.length} />
          {members.data.length === 0 && (
            <Note tone="neutral">You can see no members of this collection yet.</Note>
          )}
          {members.data.length > QUICK_FILTER_THRESHOLD && (
            <ListSearch
              count={members.data.length}
              noun={{ one: 'member', other: 'members' }}
              value={memberTerm}
              onChange={setMemberTerm}
            />
          )}
          {shownMembers.length === 0 && members.data.length > 0 && (
            <Note tone="neutral">No member matches. Clear the search to see them all.</Note>
          )}
          {shownMembers.map((item) => {
            const link = memberLink(item)
            return (
              <ListRow
                key={item.id}
                href={link.href}
                newTab={link.newTab}
                title={item.title}
                sub={item.group_label ?? undefined}
                tooltip={link.newTab ? 'Opens the reader' : 'Opens the artifact details'}
                action={
                  item.can_edit ? (
                    <Button
                      type="button"
                      variant="invisible"
                      size="small"
                      disabled={busy}
                      onClick={() => void edit(item)}
                    >
                      Edit
                    </Button>
                  ) : undefined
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
          {belongs.length > QUICK_FILTER_THRESHOLD && (
            <ListSearch
              count={belongs.length}
              noun={{ one: 'collection', other: 'collections' }}
              value={partTerm}
              onChange={setPartTerm}
            />
          )}
          {shownBelongs.length === 0 && (
            <Note tone="neutral">No collection matches. Clear the search to see them all.</Note>
          )}
          {shownBelongs.map((item) => (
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
