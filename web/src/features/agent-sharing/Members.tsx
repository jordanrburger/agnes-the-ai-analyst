import { AppLink } from '../../patterns/AppLink'
import { ButtonInline, TextInput } from '@keboola/design'
import { PersonAvatar } from '../../patterns/PersonAvatar'
import { Search } from '@keboola/design/icons'
import { useContext, useState } from 'react'
import { adminAgentsApi } from '../admin-agents/api'
import { useGroupMembers } from './api'
import { MEMBER_PEEK, SMALL_GROUP, memberNames, memberView, type Member } from './reviewModel'
import type { ShareRequest } from './requests'
import { StateView } from '../../patterns/StateView'
import { useUrlSearchTerm } from '../../patterns/listState'
import { InlineSidePanelContext } from '../../patterns/PaneHost'
import { matchesAllTerms } from '../../patterns/quickFilter'

function MemberRow({ member, owner }: { member: Member; owner: boolean }) {
  const off = member.active === false
  return (
    <li className="rv-mem__p" data-off={off ? '' : undefined}>
      <PersonAvatar
        aria-hidden
        user={{ name: member.name ?? undefined, email: member.email }}
        size={22}
      />
      <span className="rv-mem__who">
        {member.name || member.email}
        {member.name && <small>{member.email}</small>}
      </span>
      {(owner || off) && <span className="rv-mem__tag">{owner ? 'Owner' : 'Deactivated'}</span>}
    </li>
  )
}

export const PEOPLE_PARAM = 'people_q'

export function usePeopleSearch(count?: number) {
  const inline = useContext(InlineSidePanelContext)
  return { ...useUrlSearchTerm(PEOPLE_PARAM, { enabled: inline, count }), inline }
}

/** The people in the requested group: the whole list for a small one, search and a
    peek for a big one. Fetched only once it is mounted (the Who line opens it). */
export function Members({
  item,
  client,
}: {
  item: ShareRequest
  client: ReturnType<typeof adminAgentsApi>
}) {
  const query = useGroupMembers(client, item.request.group_id, true)
  const { term: search, setTerm: setSearch } = usePeopleSearch(
    query.isSuccess ? memberView(query.data, item.row.owner_id ?? null).ordered.length : undefined,
  )
  const [all, setAll] = useState(false)
  if (query.isPending) return <StateView state="loading" message="Loading people…" />
  if (query.isError)
    return (
      <div className="rv-mem__note">
        The people couldn’t be loaded.{' '}
        <ButtonInline type="button" onClick={() => void query.refetch()}>
          Try again
        </ButtonInline>
      </div>
    )
  const view = memberView(query.data, item.row.owner_id ?? null)
  if (view.ordered.length === 0) return <div className="rv-mem__note">No one is in this group.</div>
  const big = view.ordered.length > SMALL_GROUP
  const searchable = big || (search !== '' && view.ordered.length > 0)
  const term = search.trim()
  const list = term
    ? view.ordered.filter((m) => matchesAllTerms([m.name ?? '', m.email], search))
    : all || !big
      ? view.ordered
      : view.ordered.slice(0, MEMBER_PEEK)
  return (
    <div className="rv-mem">
      {searchable && (
        <TextInput
          prefix={<Search aria-hidden />}
          value={search}
          onValueChange={setSearch}
          placeholder={`Search ${view.counted} people`}
          aria-label={`Search ${view.counted} people`}
        />
      )}
      <ul className="rv-mem__list" data-scroll={big && (all || term) ? '' : undefined}>
        {list.map((m) => (
          <MemberRow key={m.user_id} member={m} owner={m.user_id === item.row.owner_id} />
        ))}
      </ul>
      {searchable && list.length === 0 && <div className="rv-mem__note">No one matches.</div>}
      {big && (
        <div className="rv-mem__more">
          {!all && !term ? (
            <ButtonInline type="button" onClick={() => setAll(true)}>
              Show all {view.counted}
            </ButtonInline>
          ) : (
            <span />
          )}
          <AppLink
            className="rv-link"
            href={`/admin/access?group=${encodeURIComponent(item.request.group_id ?? '')}`}
          >
            Open group in Access ›
          </AppLink>
        </div>
      )}
    </div>
  )
}

export function MemberNames({
  client,
  groupId,
  ownerId,
}: {
  client: ReturnType<typeof adminAgentsApi>
  groupId: string | null | undefined
  ownerId: string | null | undefined
}) {
  const query = useGroupMembers(client, groupId, true)
  if (!query.data) return null
  const names = memberNames(memberView(query.data, ownerId ?? null))
  return names ? <span className="rd-names">{names}</span> : null
}
