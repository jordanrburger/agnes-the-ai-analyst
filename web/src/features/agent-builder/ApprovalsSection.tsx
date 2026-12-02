import { Badge, Button, ButtonInline, Collapsible, SearchInput } from '@keboola/design'
import { ChevronDown, ChevronRight } from '@keboola/design/icons'
import { useEffect, useRef, useState } from 'react'
import { AppLink, Note, StateView } from '../../patterns'
import { BuilderItem, BuilderSection } from '../../patterns/BuilderShell'
import {
  APPROVAL_PAGE,
  AREA_ORDER,
  approvalsSummary,
  approvedEntries,
  areaMeta,
  areaOf,
  loadFailure,
  loadFailureSummary,
  staleText,
  type ApprovalGroup,
  type ApprovalItem,
} from '../agent-settings/autonomyModel'
import { MyApprovalLevel } from './MyApprovalLevel'
import { WordSwitch } from './WordSwitch'
import { SectionLoadFailure, type SectionChrome } from './SectionLoadFailure'
import type { Autonomy } from '../agent-settings/useAutonomy'

type Approvals = Autonomy['approvals']

function Mutating() {
  return (
    <Badge color="amber-inverse" title="Can change state">
      Mutating
    </Badge>
  )
}

function ToolRow({
  item,
  approvals,
  covered = false,
}: {
  item: ApprovalItem
  approvals: Approvals
  covered?: boolean
}) {
  const on = approvals.keys?.includes(item.key) ?? false
  const focused = approvals.focus?.item?.key === item.key
  const row = useRef<HTMLDivElement | null>(null)
  useEffect(() => {
    if (focused) row.current?.scrollIntoView({ block: 'center' })
  }, [focused])
  return (
    <div ref={row} className="tw:flex tw:items-center tw:justify-between tw:gap-2">
      <span className="tw:flex tw:items-center tw:gap-2 tw:text-sm">
        {focused ? <strong>{item.label}</strong> : item.label}
        {item.mutating && <Mutating />}
        {focused && <Badge color="blue-inverse">The tool the run needed</Badge>}
      </span>
      <WordSwitch
        word={covered ? 'Via source' : on ? 'Without asking' : 'Asks'}
        checked={on || covered}
        disabled={covered || approvals.busy}
        title={covered ? 'Covered by the source-wide approval' : undefined}
        label={`Run ${item.label} without asking in unattended runs`}
        onChange={() => approvals.toggle(item.key)}
      />
    </div>
  )
}

function SourceGroup({ group, approvals }: { group: ApprovalGroup; approvals: Approvals }) {
  const sourceKey = group.sourceId ? `source:${group.sourceId}` : null
  const sourceOn = !!sourceKey && (approvals.keys?.includes(sourceKey) ?? false)
  return (
    <BuilderItem
      title={group.name}
      actions={
        sourceKey && (
          <WordSwitch
            word="All tools of this source"
            checked={sourceOn}
            disabled={approvals.busy}
            label={`Run every tool of ${group.name} without asking in unattended runs`}
            onChange={() => approvals.toggle(sourceKey)}
          />
        )
      }
    >
      {group.items.map((item) => (
        <ToolRow
          key={item.key}
          item={item}
          approvals={approvals}
          covered={sourceOn && item.kind === 'passthrough'}
        />
      ))}
    </BuilderItem>
  )
}

function ApprovedBlock({ approvals }: { approvals: Approvals }) {
  const entries = approvedEntries(approvals.keys ?? [], approvals.groups)
  if (!entries.length) return null
  return (
    <BuilderItem title={`Approved (${entries.length})`}>
      {entries.map((entry) => (
        <div key={entry.key} className="tw:flex tw:items-center tw:justify-between tw:gap-2">
          <span className="tw:flex tw:items-center tw:gap-2 tw:text-sm">
            {entry.label}
            {entry.source && <span className="tw:text-muted-foreground">{entry.source}</span>}
            {entry.mutating && <Mutating />}
          </span>
          <WordSwitch
            word="Without asking"
            checked
            disabled={approvals.busy}
            label={`Stop running ${entry.label} without asking`}
            onChange={() => approvals.toggle(entry.key)}
          />
        </div>
      ))}
    </BuilderItem>
  )
}

function Area({
  name,
  items,
  approvals,
  open,
  onOpenChange,
  paged,
}: {
  name: string
  items: ApprovalItem[]
  approvals: Approvals
  open: boolean
  onOpenChange: (open: boolean) => void
  paged: boolean
}) {
  const [limit, setLimit] = useState(APPROVAL_PAGE)
  const list = useRef<HTMLDivElement | null>(null)
  const revealFrom = useRef<number | null>(null)
  const shown = paged ? items.slice(0, limit) : items
  const left = items.length - shown.length
  const approved = items.filter((item) => approvals.keys?.includes(item.key)).length
  useEffect(() => {
    if (revealFrom.current == null) return
    const rows = list.current?.querySelectorAll<HTMLButtonElement>('[aria-pressed]')
    rows?.[revealFrom.current]?.focus()
    revealFrom.current = null
  }, [limit])
  return (
    <Collapsible open={open} onOpenChange={onOpenChange}>
      <Collapsible.Trigger asChild>
        <ButtonInline>
          {open ? <ChevronDown aria-hidden size={14} /> : <ChevronRight aria-hidden size={14} />}
          {name} · {areaMeta(items.length, approved)}
        </ButtonInline>
      </Collapsible.Trigger>
      <Collapsible.Content forceMount hidden={!open}>
        <div ref={list} className="tw:flex tw:flex-col tw:gap-2 tw:pt-2">
          {shown.map((item) => (
            <ToolRow key={item.key} item={item} approvals={approvals} />
          ))}
          {left > 0 && (
            <span>
              <Button
                variant="secondary"
                size="small"
                onClick={() => {
                  revealFrom.current = limit
                  setLimit(limit + APPROVAL_PAGE)
                }}
              >
                Show more ({left} left)
              </Button>
            </span>
          )}
        </div>
      </Collapsible.Content>
    </Collapsible>
  )
}

function AgnesTools({ group, approvals }: { group: ApprovalGroup; approvals: Approvals }) {
  const [openAreas, setOpenAreas] = useState<Record<string, boolean>>({})
  const query = approvals.query.trim().toLowerCase()
  const buckets = new Map<string, ApprovalItem[]>()
  for (const item of group.items) {
    const area = areaOf(item.label)
    buckets.set(area, [...(buckets.get(area) ?? []), item])
  }
  const matches = (item: ApprovalItem) => !query || item.label.toLowerCase().includes(query)
  const areas = AREA_ORDER.flatMap((name) => {
    const items = (buckets.get(name) ?? []).filter(matches)
    return items.length ? [{ name, items }] : []
  })
  const shown = group.items.filter(matches).length
  return (
    <BuilderItem title="Agnes tools">
      <span className="tw:flex tw:items-center tw:gap-2">
        <SearchInput
          aria-label="Search Agnes tools by name"
          placeholder="Search Agnes tools by name…"
          value={approvals.query}
          disableDebounce
          onValueChange={approvals.setQuery}
        />
        <span className="tw:shrink-0 tw:text-sm tw:text-muted-foreground">
          {shown} of {group.items.length}
        </span>
      </span>
      {areas.length ? (
        areas.map((area) => (
          <Area
            key={area.name}
            name={area.name}
            items={area.items}
            approvals={approvals}
            open={query ? true : !!openAreas[area.name]}
            onOpenChange={(open) => setOpenAreas((was) => ({ ...was, [area.name]: open }))}
            paged={!query}
          />
        ))
      ) : (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          Nothing matches “{approvals.query}”.
        </p>
      )}
    </BuilderItem>
  )
}

function FocusNote({ approvals }: { approvals: Approvals }) {
  const focus = approvals.focus
  if (!focus) return null
  if (focus.missing)
    return (
      <Note tone="warn">
        This agent can’t use <strong>{focus.missing}</strong>: none of its connections offers it, or
        an admin hasn’t allowed it yet, so it isn’t in this list. Ask an admin to add or allow it.
      </Note>
    )
  const item = focus.item
  if (!item) return null
  if (approvals.data?.approvals.includes(item.key))
    return (
      <Note tone="neutral">
        <strong>{item.label}</strong> can now run without asking in unattended runs. The flagged run
        stays on the <AppLink href="/agents/schedules?show=attention">Schedules tab</AppLink> until
        you dismiss it or a later run succeeds.
      </Note>
    )
  return (
    <Note tone="warn">
      A scheduled run was refused <strong>{item.label}</strong> because nobody was there to approve
      it. Switch it to <em>Without asking</em> below, then press Save at the top.
    </Note>
  )
}

export function ApprovalsSection({
  chrome,
  autonomy,
}: {
  chrome: SectionChrome
  autonomy: Autonomy
}) {
  const approvals = autonomy.approvals
  const failure = approvals.error ? loadFailure(approvals.error) : null
  const mcp = approvals.groups.filter((group) => group.kind !== 'agnes')
  const agnes = approvals.groups.find((group) => group.kind === 'agnes')
  const nothing = !mcp.length && !agnes?.items.length
  return (
    <BuilderSection
      {...chrome}
      title="Unattended approvals"
      note="what it may do alone"
      summary={
        failure
          ? loadFailureSummary(failure)
          : approvalsSummary(approvals.data ? approvals.keys : null, approvals.dirty)
      }
    >
      {autonomy.target && (
        <MyApprovalLevel agentId={autonomy.target.id} client={autonomy.client} owner />
      )}
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        A run nobody is watching cannot answer an approval card, so it is denied. Pre-approve the
        tools it may use without asking.
      </p>
      {failure ? (
        <SectionLoadFailure kind={failure} what="Unattended approvals" />
      ) : !approvals.data ? (
        <StateView state="loading" message="Loading tools…" />
      ) : (
        <>
          {approvals.dirty && (
            <span className="tw:flex tw:items-center tw:gap-3">
              <span className="tw:text-sm tw:text-muted-foreground">
                Not saved yet. Use Save at the top.
              </span>
              <Button
                variant="secondary"
                size="small"
                disabled={approvals.busy}
                onClick={approvals.revert}
              >
                Revert
              </Button>
            </span>
          )}
          <FocusNote approvals={approvals} />
          {nothing ? (
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
              Nothing this agent can reach asks for approval.
            </p>
          ) : (
            <>
              {mcp.map((group) => (
                <SourceGroup key={group.name} group={group} approvals={approvals} />
              ))}
              <ApprovedBlock approvals={approvals} />
              {agnes && agnes.items.length > 0 && (
                <AgnesTools group={agnes} approvals={approvals} />
              )}
            </>
          )}
          {approvals.stale.length > 0 && (
            <Note tone="neutral" actions={[{ label: 'Clear them', onClick: approvals.clearStale }]}>
              {staleText(approvals.stale.length)}
            </Note>
          )}
          {approvals.message && (
            <Note tone="danger" role="alert">
              {approvals.message}
            </Note>
          )}
          <Note tone="neutral">
            Approving never widens what the agent can reach — only whether an unattended run may use
            it without a card. A <strong>mutating</strong> MCP tool also needs an admin’s{' '}
            <code>allow_mutating</code> grant for this agent; without it the call is still refused.
          </Note>
        </>
      )}
    </BuilderSection>
  )
}
