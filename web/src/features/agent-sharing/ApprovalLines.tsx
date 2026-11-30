import { ButtonInline } from '@keboola/design'
import { Eye, Globe, Lock, KeyRound, Maximize2, PenLine, Plus, Users } from '@keboola/design/icons'
import { useState, type ReactNode } from 'react'
import type { adminAgentsApi } from '../admin-agents/api'
import { MemberNames, Members, usePeopleSearch } from './Members'
import type { ShareRequest } from './requests'
import type { LineIcon, SummaryLine } from './reviewModel'

const ICON: Record<LineIcon, ReactNode> = {
  users: <Users className="rd-ic" aria-hidden />,
  globe: <Globe className="rd-ic" aria-hidden />,
  grow: <Maximize2 className="rd-ic" aria-hidden />,
  key: <KeyRound className="rd-ic" aria-hidden />,
  lock: <Lock className="rd-ic" aria-hidden />,
  eye: <Eye className="rd-ic" aria-hidden />,
  pen: <PenLine className="rd-ic" aria-hidden />,
  plus: <Plus className="rd-ic" aria-hidden />,
}

/** The “If you approve” lines: icon, a small muted key, the value. The panel shows them on its
    one shaded block, with a “See people” action under Who; the confirm dialog shows the same
    lines flat. Colour marks only the icon and key of a risky line. */
export function ApprovalLines({
  lines,
  flat = false,
  people,
  client,
}: {
  lines: SummaryLine[]
  flat?: boolean
  client?: ReturnType<typeof adminAgentsApi>
  /** Lets the Who line expand the group's members (a group request in the panel). */
  people?: ShareRequest
}) {
  const restored = usePeopleSearch()
  const [open, setOpen] = useState(restored.inline && restored.term.trim() !== '')
  return (
    <div className="rd-ifa" data-flat={flat ? '' : undefined} data-testid="approval-lines">
      {!flat && <h5>If you approve</h5>}
      {lines.map((line) => {
        const seePeople = line.key === 'who' && people && client && !people.request.is_everyone
        return (
          <div
            key={line.key}
            className="rd-ln"
            data-tone={line.tone ?? undefined}
            data-testid={`line-${line.key}`}
          >
            {ICON[line.icon]}
            <div>
              <span className="rd-k">{line.label}</span>
              {line.segs.map((seg, i) =>
                seg.bold ? <b key={i}>{seg.text}</b> : <span key={i}>{seg.text}</span>,
              )}
              {seePeople && !open && (
                <MemberNames
                  client={client}
                  groupId={people.request.group_id}
                  ownerId={people.row.owner_id}
                />
              )}
            </div>
            {seePeople && (
              <ButtonInline
                type="button"
                variant="custom"
                color="custom"
                className="rd-more"
                aria-expanded={open}
                onClick={() => setOpen((v) => !v)}
              >
                {open ? 'Hide people' : 'See people'}
              </ButtonInline>
            )}
            {seePeople && open && (
              <div className="rd-ln__people">
                <Members item={people} client={client} />
              </div>
            )}
          </div>
        )
      })}
    </div>
  )
}

/** One muted line under the approval lines: approving is not re-reviewed later. */
export function ApprovalScope({ owner, flat = false }: { owner: string; flat?: boolean }) {
  return (
    <p className="rd-later" data-flat={flat ? '' : undefined} data-testid="approval-scope">
      Approval also covers changes {owner} makes to this agent later.
    </p>
  )
}
