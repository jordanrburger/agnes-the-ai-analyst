import { Button, FormGroup, Label, Select } from '@keboola/design'
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { humanError } from '../../api/errorMessages'
import { ListRow, Note, SidePanelSection, StateView, StatusMark } from '../../patterns'
import { toast } from '../../patterns/toast'
import { computersApi, COMPUTERS_KEY } from '../computers/api'
import { openDock } from '../computers/dock'
import { useBrand } from '../../brand'
import {
  browserUnknownHeading,
  BROWSER_UNKNOWN_NOTE,
  NO_BROWSER_HEADING,
  noBrowserNote,
  computerStatus,
  hasNoBrowser,
  hasUnknownBrowser,
  isAsleep,
} from '../computers/model'
import { panelKeys, type AgentComputer, type AgentPanel, type AgentPanelApi } from './api'
import {
  OLD_MACHINE_LINE,
  OWN_COMPUTER,
  assignmentOf,
  computerChips,
  computerChoices,
  computerSourceLine,
} from './model'

const POLL_MS = 10_000
const STARTING_POLL_MS = 3_000

export function ComputerSection({ api, panel }: { api: AgentPanelApi; panel: AgentPanel }) {
  const brand = useBrand()
  const queryClient = useQueryClient()
  const [saved, setSaved] = useState(false)
  const key = panelKeys.computer(panel.slug)
  const query = useQuery({
    queryKey: key,
    queryFn: () => api.computer(panel.slug),
    retry: false,
    refetchInterval: (current) =>
      current.state.data?.computer?.status === 'starting' ? STARTING_POLL_MS : POLL_MS,
  })
  const computers = useQuery({
    queryKey: COMPUTERS_KEY,
    queryFn: computersApi.list,
    retry: false,
    refetchInterval: POLL_MS,
  })
  const settle = (fresh: AgentComputer) => {
    queryClient.setQueryData(key, fresh)
    void queryClient.invalidateQueries({ queryKey: COMPUTERS_KEY })
  }
  const power = useMutation({
    mutationFn: (wake: boolean) =>
      wake ? api.startComputer(panel.slug) : api.hibernateComputer(panel.slug),
    onSuccess: settle,
    meta: { errorShownInline: true, success: { inPlace: true } },
  })
  const assign = useMutation({
    mutationFn: (computer: string) => api.assignComputer(panel.agent_id, computer),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: key })
      void queryClient.invalidateQueries({ queryKey: COMPUTERS_KEY })
    },
    meta: { errorShownInline: true, success: { inPlace: true } },
  })
  if (query.isPending) return <StateView state="loading" message="Loading its computer…" />
  if (query.isError)
    return (
      <SidePanelSection title="Computer">
        <Note tone="danger" actions={[{ label: 'Try again', onClick: () => void query.refetch() }]}>
          Couldn’t load the computer it works on.
        </Note>
      </SidePanelSection>
    )
  const answer = query.data
  const computer = answer.computer
  const status = computer ? computerStatus(computer, true) : null
  const asleep = computer ? isAsleep(computer) : true
  const before = assignmentOf(answer)
  const choose = (next: string | null) => {
    const value = next ?? ''
    if (value === before) return
    const label = computerChoices(answer, computers.data ?? []).find(
      (c) => c.value === value,
    )?.label
    assign.mutate(value, {
      onError: (error) => toast.error(`Couldn’t change its computer: ${humanError(error)}`),
      onSuccess: () => {
        setSaved(true)
        toast.success(`Runs on ${label ?? 'another computer'}. ${OLD_MACHINE_LINE}`, {
          action: {
            label: 'Undo',
            onClick: () =>
              assign.mutate(before, {
                onSuccess: () => toast.success('Computer restored'),
                onError: (error) =>
                  toast.error(`Couldn’t restore its computer: ${humanError(error)}`),
              }),
          },
        })
      },
    })
  }
  const togglePower = () =>
    power.mutate(asleep, {
      onSuccess: () =>
        toast.success(asleep ? 'Starting its computer' : 'Its computer is asleep', {
          timeout: 2500,
        }),
      onError: (error) =>
        toast.error(
          `Couldn’t ${asleep ? 'start' : 'hibernate'} its computer: ${humanError(error)}`,
        ),
    })
  return (
    <SidePanelSection
      title="Runs on"
      description={
        saved ? `${computerSourceLine(answer)} ${OLD_MACHINE_LINE}` : computerSourceLine(answer)
      }
      end={
        <span className="tw:flex tw:items-center tw:gap-2">
          {saved ? <span className="tw:text-sm tw:text-muted-foreground">Saved</span> : null}
          {computer ? (
            <Button variant="secondary" size="small" onClick={() => openDock(computer.id)}>
              Open
            </Button>
          ) : null}
        </span>
      }
    >
      {computers.data ? (
        <FormGroup>
          <Label htmlFor={`agent-computer-${panel.agent_id}`}>Computer</Label>
          <Select
            id={`agent-computer-${panel.agent_id}`}
            items={computerChoices(answer, computers.data)}
            value={before}
            disabled={assign.isPending}
            onValueChange={choose}
          />
        </FormGroup>
      ) : null}
      {computer && status ? (
        <>
          <ListRow
            interactive={false}
            title={computer.name}
            sub={computerChips(computer).join(' · ') || undefined}
            meta={<StatusMark tone={status.tone} label={status.label} />}
          />
          <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
            <Button
              variant="secondary"
              size="small"
              disabled={power.isPending}
              onClick={togglePower}
            >
              {asleep ? 'Start' : 'Hibernate'}
            </Button>
          </div>
        </>
      ) : null}
      {answer.source !== 'own' ? (
        <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
          <Button
            variant="secondary"
            size="small"
            disabled={assign.isPending}
            onClick={() => choose(OWN_COMPUTER)}
          >
            {assign.isPending ? 'Creating…' : '+ New computer for this agent'}
          </Button>
        </div>
      ) : null}
      {computer && hasNoBrowser(computer) ? (
        <Note tone="warn" heading={NO_BROWSER_HEADING}>
          {noBrowserNote(brand.full)}
        </Note>
      ) : null}
      {computer && hasUnknownBrowser(computer) ? (
        <Note tone="neutral" heading={browserUnknownHeading(brand.full)}>
          {BROWSER_UNKNOWN_NOTE}
        </Note>
      ) : null}
    </SidePanelSection>
  )
}
