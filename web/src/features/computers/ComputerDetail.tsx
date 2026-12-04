import { Badge, Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import {
  AppLink,
  ConfirmAction,
  DetailPage,
  FactList,
  PrimaryActionButton,
  ResourceChip,
  ResourceGroup,
  Note,
  ResourcePicker,
  StateView,
  Timestamp,
  formatBytes,
  formatNumber,
  pluralize,
  type PickerItem,
} from '../../patterns'
import {
  COMPUTERS_KEY,
  OWN_AGENTS_KEY,
  computerKey,
  computersApi,
  ownAgents,
  useComputer,
  useHand,
  useHibernateComputer,
  useStartComputer,
  screenProbeKey,
  useTeach,
} from './api'
import { ComputerScreen, useScreenPick } from './ComputerScreen'
import { FilesSection } from './FilesSection'
import { HandRequestCard } from './HandRequestCard'
import { LoginsSection } from './LoginsSection'
import { ServicesSection } from './ServicesSection'
import { SitesSection } from './SitesSection'
import { TeachDialog } from './TeachDialog'
import { humanError } from '../../api/errorMessages'
import { SnapshotsActions, SnapshotsSection } from './SnapshotsSection'
import { useBrand } from '../../brand'
import {
  browserUnknownHeading,
  BROWSER_UNKNOWN_NOTE,
  KIND_WORDS,
  LEAD_DEFAULT,
  LEAD_OTHER,
  NO_BROWSER_HEADING,
  noBrowserNote,
  OWNER_DISPLAY,
  computerStatus,
  handControl,
  hasNoBrowser,
  hasUnknownBrowser,
  isAsleep,
  screenLine,
  type Computer,
} from './model'

type Confirming = 'reset' | 'remove' | null

export function ComputerDetail({
  id,
  computers,
  backHref,
  fromHref,
  addSite,
  onAddSiteDone,
  onRemoved,
}: {
  id: string
  computers: Computer[]
  backHref: string | undefined
  fromHref?: string
  addSite?: string
  onAddSiteDone?: () => void
  onRemoved: () => void
}) {
  const brand = useBrand()
  const client = useQueryClient()
  const query = useComputer(id)
  const start = useStartComputer()
  const hibernate = useHibernateComputer()
  const hand = useHand()
  const teach = useTeach()
  const pick = useScreenPick(query.data)
  const [saving, setSaving] = useState(false)
  const [confirming, setConfirming] = useState<Confirming>(null)
  const [picking, setPicking] = useState(false)
  const agents = useQuery({
    queryKey: OWN_AGENTS_KEY,
    queryFn: ownAgents,
    enabled: picking,
  })
  const refresh = (computer: Computer) => {
    client.setQueryData(computerKey(computer.id), computer)
    void client.invalidateQueries({ queryKey: COMPUTERS_KEY })
  }
  const reset = useMutation({
    mutationFn: () => computersApi.reset(id),
    meta: { success: 'Computer reset. Your files and logins are kept.', errorShownInline: true },
    onSuccess: (computer) => {
      setConfirming(null)
      client.removeQueries({ queryKey: screenProbeKey(computer.id) })
      refresh(computer)
    },
  })
  const remove = useMutation({
    mutationFn: () => computersApi.remove(id),
    meta: { success: 'Computer removed', errorShownInline: true },
    onSuccess: () => {
      setConfirming(null)
      client.removeQueries({ queryKey: computerKey(id) })
      void client.invalidateQueries({ queryKey: COMPUTERS_KEY })
      onRemoved()
    },
  })
  const assign = useMutation({
    mutationFn: (agentIds: string[]) => computersApi.setAgents(id, agentIds),
    meta: { success: 'Agents assigned' },
    onSuccess: (computer) => {
      setPicking(false)
      refresh(computer)
    },
  })
  const elsewhere = new Map<string, string>()
  for (const other of computers)
    if (other.id !== id) for (const agent of other.agents ?? []) elsewhere.set(agent.id, other.name)
  const here = new Set((query.data?.agents ?? []).map((agent) => agent.id))
  const name = query.data?.name ?? 'this computer'
  return (
    <>
      <DetailPage<Computer>
        key={id}
        query={query}
        wide
        loading="Loading computer"
        notFound="This computer no longer exists. Pick another one from the list."
        header={(computer) => {
          const status = computerStatus(computer, true)
          return {
            eyebrow: 'Computer',
            title: computer.name,
            subtitle: computer.is_default ? LEAD_DEFAULT : LEAD_OTHER,
            back: fromHref
              ? { href: fromHref, label: 'Back to the conversation' }
              : backHref
                ? { href: backHref, label: 'Computers' }
                : undefined,
            status,
            badges: computer.is_default ? (
              <Badge variant="tag" color="gray-inverse">
                Default
              </Badge>
            ) : undefined,
            primaryAction: isAsleep(computer) ? (
              <PrimaryActionButton
                action={{
                  label: start.isPending ? 'Starting…' : 'Start',
                  hint: 'Wakes the computer with its files and logins as you left them.',
                  onClick: () => {
                    if (!start.isPending) start.mutate(computer)
                  },
                }}
              />
            ) : undefined,
            menu: [
              ...(computer.status === 'running' || computer.status === 'starting'
                ? [
                    {
                      label: hibernate.isPending ? 'Hibernating…' : 'Hibernate',
                      onSelect: () => {
                        if (!hibernate.isPending) hibernate.mutate(computer)
                      },
                    },
                  ]
                : []),
              { label: 'Reset', onSelect: () => setConfirming('reset') },
              {
                label: 'Remove',
                danger: true,
                onSelect: () => setConfirming('remove'),
              },
            ],
            menuLabel: `More for ${computer.name}`,
          }
        }}
        sections={(computer) => [
          {
            id: 'screen',
            title: 'Screen',
            actions: (() => {
              const control = handControl(computer)
              const unsaved = computer.teach?.unsaved_recording_id
              if (!control.shown && !unsaved) return undefined
              return (
                <>
                  {computer.held && computer.teach ? (
                    computer.teach.recording_id ? (
                      <Button onClick={() => setSaving(true)}>Stop and save</Button>
                    ) : (
                      <>
                        {unsaved ? (
                          <Button onClick={() => setSaving(true)}>Save the taught task</Button>
                        ) : null}
                        <Button
                          disabled={teach.start.isPending}
                          disabledReason={
                            computer.held_screen
                              ? "Teaching records your own screen. Hand the agent's screen back first."
                              : undefined
                          }
                          onClick={() => teach.start.mutate(computer)}
                        >
                          Teach a task
                        </Button>
                      </>
                    )
                  ) : unsaved ? (
                    <Button onClick={() => setSaving(true)}>Save the taught task</Button>
                  ) : null}
                  {control.shown ? (
                    control.hold ? (
                      <Button
                        disabled={hand.give.isPending}
                        onClick={() => hand.give.mutate(computer)}
                      >
                        {hand.give.isPending ? 'Handing back…' : 'Hand back'}
                      </Button>
                    ) : (
                      <Button
                        disabled={hand.take.isPending}
                        disabledReason={control.disabledReason}
                        onClick={() =>
                          hand.take.mutate({
                            id: computer.id,
                            display: pick.shown?.display ?? OWNER_DISPLAY,
                          })
                        }
                      >
                        {hand.take.isPending ? 'Taking control…' : 'Take control'}
                      </Button>
                    )
                  ) : null}
                </>
              )
            })(),
            body: (
              <>
                <HandRequestCard
                  computer={computer}
                  blockedReason={handControl(computer).disabledReason}
                  onTake={() => hand.take.mutate(computer)}
                />
                {hasNoBrowser(computer) ? (
                  <Note tone="warn" heading={NO_BROWSER_HEADING}>
                    {noBrowserNote(brand.full)}
                  </Note>
                ) : null}
                {hasUnknownBrowser(computer) ? (
                  <Note tone="neutral" heading={browserUnknownHeading(brand.full)}>
                    {BROWSER_UNKNOWN_NOTE}
                  </Note>
                ) : null}
                {computer.browser && !isAsleep(computer) && computer.status === 'running' ? (
                  <Note tone="neutral">{screenLine(computer, true)}</Note>
                ) : null}
                {computer.teach?.recording_id ? (
                  <Note tone="neutral" heading="Teaching a task">
                    Your clicks and typing are kept as steps, never passwords or screenshots. It
                    stops after 15 minutes or 200 steps.
                  </Note>
                ) : null}
                <TeachDialog
                  open={saving}
                  busy={teach.stop.isPending}
                  error={teach.stop.error ? humanError(teach.stop.error) : undefined}
                  onCancel={() => {
                    teach.stop.reset()
                    setSaving(false)
                  }}
                  onSave={(name) =>
                    teach.stop.mutate(
                      {
                        id: computer.id,
                        name,
                        recordingId: computer.teach?.recording_id
                          ? null
                          : computer.teach?.unsaved_recording_id,
                      },
                      { onSuccess: () => setSaving(false) },
                    )
                  }
                />
                <ComputerScreen computer={computer} pick={pick} />
              </>
            ),
          },
          {
            id: 'files',
            title: 'Files',
            body: <FilesSection computer={computer} />,
          },
          {
            id: 'services',
            title: 'Services',
            body: <ServicesSection computer={computer} />,
          },
          {
            id: 'logins',
            title: 'Logins',
            meta: 'Saved by the vault, never shown to an agent.',
            hidden: !computer.logins,
            body: computer.logins ? <LoginsSection computer={computer} /> : null,
          },
          {
            id: 'sites',
            title: 'Allowed sites',
            meta: 'The sites the browser may open. Empty means any site.',
            hidden: !computer.browser,
            body: computer.browser ? (
              <SitesSection computer={computer} prefill={addSite} onPrefillDone={onAddSiteDone} />
            ) : null,
          },
          {
            id: 'agents',
            title: 'Agents',
            meta: computer.is_default
              ? 'Agents with no computer of their own run here too.'
              : undefined,
            actions: <Button onClick={() => setPicking(true)}>Assign…</Button>,
            body:
              (computer.agents ?? []).length === 0 ? (
                <StateView
                  state="empty"
                  message="No agent is assigned to this computer. Assign one to have its runs work here."
                />
              ) : (
                <ResourceGroup label="Assigned">
                  {(computer.agents ?? []).map((agent) => (
                    <ResourceChip
                      key={agent.id}
                      kind="agent"
                      name={agent.name}
                      href={`/agents?open=${encodeURIComponent(agent.id)}`}
                    />
                  ))}
                </ResourceGroup>
              ),
          },
          {
            id: 'snapshots',
            title: 'Snapshots',
            hidden: !computer.snapshots,
            actions: computer.snapshots ? <SnapshotsActions computer={computer} /> : undefined,
            body: computer.snapshots ? <SnapshotsSection computer={computer} /> : null,
          },
          {
            id: 'settings',
            title: 'Settings',
            body: (
              <FactList
                layout="rows"
                label="Computer settings"
                facts={[
                  {
                    label: 'Agents on this computer',
                    value: (computer.agents ?? []).length
                      ? (computer.agents ?? []).map((agent) => agent.name).join(', ')
                      : 'None',
                  },
                  ...(computer.sleeps_after_minutes == null
                    ? []
                    : [
                        {
                          label: 'Sleeps after',
                          value: `${computer.sleeps_after_minutes} min idle`,
                        },
                      ]),
                  {
                    label: 'Kind',
                    value: KIND_WORDS[computer.kind] ?? computer.kind,
                  },
                  {
                    label: 'CPUs',
                    value:
                      computer.cpus === null || computer.cpus === undefined
                        ? '—'
                        : pluralize(computer.cpus, 'CPU'),
                  },
                  {
                    label: 'Memory',
                    value: computer.memory_mb ? formatBytes(computer.memory_mb * 1024 * 1024) : '—',
                  },
                  {
                    label: 'Disk',
                    value: computer.disk_gb ? `${formatNumber(computer.disk_gb)} GB` : '—',
                  },
                  {
                    label: 'Created',
                    value: <Timestamp value={computer.created_at} />,
                  },
                  {
                    label: 'Last used',
                    value: <Timestamp value={computer.last_used_at} empty="Not used yet" />,
                  },
                ]}
              />
            ),
          },
        ]}
      />
      <ConfirmAction
        open={confirming === 'reset'}
        title={`Reset ${name}?`}
        body="Reset keeps your files and logins. The computer is rebuilt from a fresh image, so anything you installed outside your home folder, and anything running on it, is lost."
        confirmLabel="Reset"
        busyLabel="Resetting…"
        busy={reset.isPending}
        error={reset.error ? humanError(reset.error) : undefined}
        onCancel={() => {
          reset.reset()
          setConfirming(null)
        }}
        onConfirm={() => reset.mutate()}
      />
      <ConfirmAction
        open={confirming === 'remove'}
        title={`Remove ${name}?`}
        body={
          query.data?.is_default
            ? 'The computer and its files are deleted. A new, empty My computer is created the next time you open Computers.'
            : 'The computer and its files are deleted. Agents assigned to it run on your default computer afterwards.'
        }
        confirmLabel="Remove"
        busyLabel="Removing…"
        busy={remove.isPending}
        error={remove.error ? humanError(remove.error) : undefined}
        onCancel={() => {
          remove.reset()
          setConfirming(null)
        }}
        onConfirm={() => remove.mutate()}
      />
      <ResourcePicker
        open={picking}
        title={`Assign agents to ${name}`}
        source="computer-agents"
        noun={{ one: 'agent', other: 'agents' }}
        kinds={[
          {
            key: 'agent',
            label: 'Your agents',
            glyph: 'agent',
            items: (agents.data ?? []).map((agent): PickerItem => ({
              id: agent.id,
              kind: 'agent',
              name: agent.name,
              meta: elsewhere.has(agent.id) ? `Now on ${elsewhere.get(agent.id)}` : undefined,
            })),
          },
        ]}
        unavailable={(item) => (here.has(item.id) ? 'Already here' : null)}
        held={(item) => here.has(item.id)}
        empty={
          agents.isError
            ? 'Could not load your agents.'
            : agents.isPending
              ? 'Reading your agents…'
              : 'You do not own any agents yet.'
        }
        footer={
          <p>
            An agent works on one computer. Assigning one that is on another computer moves it here.
            No agent to assign? <AppLink href="/agents">Create one on the Agents page</AppLink>.
          </p>
        }
        submitLabel={(count) => `Assign ${pluralize(count, 'agent')}`}
        onSubmit={(chosen) =>
          assign.mutateAsync([...here, ...chosen.map((item) => item.id)]).then(() => undefined)
        }
        onDismiss={() => setPicking(false)}
      />
    </>
  )
}
