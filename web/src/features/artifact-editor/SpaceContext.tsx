import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { GroupHeading, ListRow, ListSearch, Note } from '../../patterns'
import { matchesAllTerms, QUICK_FILTER_THRESHOLD } from '../../patterns/quickFilter'
import { errorCode, KEYS, type SpaceItem, type EditorApi } from './api'
import type { SwitchResult } from './pages'
import { InSpaces } from '../artifact-detail/InSpaces'
import { pluralize } from '../../patterns/pluralize'

export interface Listing {
  data: readonly SpaceItem[]
  partial: boolean
  locked_count?: number
}

export function memberLink(item: SpaceItem): { href: string; newTab: boolean } {
  return item.url
    ? { href: item.url, newTab: true }
    : { href: `/artifacts/${encodeURIComponent(item.id)}`, newTab: false }
}

export function useSpaceContext(
  api: EditorApi,
  artifactId: string | null,
  enabled: boolean,
  readerOn: boolean,
) {
  const members = useQuery({
    queryKey: KEYS.members(artifactId ?? ''),
    queryFn: () => api.spaceMembers(artifactId ?? ''),
    enabled: enabled && artifactId !== null,
    retry: false,
    staleTime: 60_000,
  })
  const memberships = useQuery({
    queryKey: KEYS.memberships(artifactId ?? ''),
    queryFn: () => api.spaces(artifactId ?? ''),
    enabled: enabled && artifactId !== null,
    retry: false,
    staleTime: 60_000,
  })
  const isSpace = members.isSuccess
  const homeMode = useQuery({
    queryKey: KEYS.homeMode(artifactId ?? ''),
    queryFn: () => api.homeMode(artifactId ?? ''),
    enabled: enabled && artifactId !== null && isSpace && readerOn,
    retry: false,
    staleTime: 60_000,
  })
  const failed =
    (members.isError && errorCode(members.error) !== 'not_found') || memberships.isError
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
  isSpace: boolean
  homeMode: string | null
}): boolean {
  return input.pageId === null && input.readerOn && input.isSpace && input.homeMode === 'index'
}

export function hasSpaceContext(input: {
  members: Listing | null
  memberships: Listing | null
}): boolean {
  return (
    input.members !== null ||
    (input.memberships?.data.length ?? 0) > 0 ||
    (input.memberships?.locked_count ?? 0) > 0
  )
}

export function SpaceContext({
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
  const edit = async (item: SpaceItem) => {
    setProblem(null)
    const result = await onEdit(item.id)
    if (!result.ok) setProblem(`${item.title}: ${result.message}`)
  }
  const [memberTerm, setMemberTerm] = useState('')
  const belongs = memberships?.data ?? []
  const lockedSpaces = memberships?.locked_count ?? 0
  const lockedMembers = members?.locked_count ?? 0
  const shownMembers = (members?.data ?? []).filter((item) =>
    matchesAllTerms([item.title, item.group_label ?? ''], memberTerm),
  )
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      {members && (
        <>
          <GroupHeading label="Artifacts in this space" count={members.data.length} />
          {members.data.length === 0 && lockedMembers === 0 && (
            <Note tone="neutral">No artifacts yet.</Note>
          )}
          {members.data.length > QUICK_FILTER_THRESHOLD && (
            <ListSearch
              count={members.data.length}
              noun={{ one: 'artifact', other: 'artifacts' }}
              value={memberTerm}
              onChange={setMemberTerm}
            />
          )}
          {shownMembers.length === 0 && members.data.length > 0 && (
            <Note tone="neutral">No artifact matches. Clear the search to see them all.</Note>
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
          {lockedMembers > 0 && (
            <Note tone="neutral">
              {pluralize(lockedMembers, 'more artifact')} in this space you can’t open.
            </Note>
          )}
        </>
      )}
      {(belongs.length > 0 || lockedSpaces > 0) && (
        <p style={{ margin: 0 }}>
          <InSpaces spaces={belongs} locked={lockedSpaces} />
        </p>
      )}
      {problem && <Note tone="warn">{problem}</Note>}
    </div>
  )
}
