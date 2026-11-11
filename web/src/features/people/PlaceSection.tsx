import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useState, type ReactNode } from 'react'
import { AppLink, FactList, ListRow, SidePanelSection, type Fact } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { peopleApi, unitsKey } from './api'
import {
  agentHref,
  escalationLine,
  flattenUnits,
  personHref,
  personName,
  unitLabel,
  unitParam,
  unitPathOf,
  type AgentAccountability,
} from './model'
import { NONE, PlacePicker, type PlaceOption } from './PlacePicker'
import {
  placeApi,
  placeKeys,
  placeOf,
  placeRefusal,
  usePlaceSave,
  type PlacePatch,
} from './placeApi'

export interface PlaceSectionProps {
  agentId: string
  accountability: AgentAccountability
  canEdit: boolean
}

type Picking = 'unit' | 'backup' | 'parent' | null

const FOLLOWS_PARENT = 'An agent under another agent follows that agent’s unit.'

function ChangeButton({
  label,
  disabledReason,
  onClick,
}: {
  label: string
  disabledReason?: string
  onClick: () => void
}) {
  return (
    <Button
      variant="inline"
      size="small"
      aria-label={label}
      disabled={disabledReason !== undefined}
      disabledReason={disabledReason}
      onClick={onClick}
    >
      Change
    </Button>
  )
}

function withChange(value: ReactNode, change: ReactNode | null): ReactNode {
  if (!change) return value
  return (
    <>
      {value} {change}
    </>
  )
}

function unitText(accountability: AgentAccountability): string {
  const label = unitLabel(accountability.unit_path)
  if (!label) return 'No unit'
  if (accountability.unit_source === 'owner') return `Owner’s unit · ${label}`
  if (accountability.unit_source === 'parent' && accountability.parent)
    return `${label} · follows ${accountability.parent.name}`
  return label
}

export function PlaceSection({ agentId, accountability, canEdit }: PlaceSectionProps) {
  const [given, setGiven] = useState(accountability)
  const [shown, setShown] = useState(accountability)
  if (given !== accountability) {
    setGiven(accountability)
    setShown(accountability)
  }
  const [picking, setPicking] = useState<Picking>(null)

  const units = useQuery({
    queryKey: unitsKey,
    queryFn: peopleApi.units,
    enabled: picking === 'unit',
  })
  const contacts = useQuery({
    queryKey: placeKeys.contacts(agentId),
    queryFn: () => placeApi.contacts(agentId),
    enabled: canEdit,
  })
  const parents = useQuery({
    queryKey: placeKeys.parents(agentId),
    queryFn: () => placeApi.parents(agentId),
    enabled: canEdit,
  })

  const names = useMemo(
    () => ({
      agents: new Map((parents.data ?? []).map((agent) => [agent.id, agent.name])),
      people: new Map((contacts.data ?? []).map((person) => [person.user_id, person])),
    }),
    [parents.data, contacts.data],
  )
  const save = usePlaceSave(agentId, names, setShown)

  const before = placeOf(shown)
  const close = () => {
    save.reset()
    setPicking(null)
  }
  const submit = (patch: PlacePatch) =>
    save.mutate({ patch, before }, { onSuccess: () => setPicking(null) })

  const unitOptions: PlaceOption[] | undefined = units.data
    ? [
        { value: NONE, label: 'Follow the owner’s unit' },
        ...flattenUnits(units.data.units).map((unit) => ({
          value: unitParam(unit.unit_path),
          label: unitLabel(unit.unit_path),
        })),
      ]
    : undefined
  const backupOptions: PlaceOption[] | undefined = contacts.data
    ? [
        { value: NONE, label: 'No backup' },
        ...contacts.data
          .filter((person) => person.user_id !== shown.owner.user_id)
          .map((person) => ({ value: person.user_id, label: personName(person) })),
      ]
    : undefined
  const childIds = new Set(shown.children.map((child) => child.id))
  const parentOptions: PlaceOption[] | undefined = parents.data
    ? [
        { value: NONE, label: 'Not under another agent' },
        ...parents.data
          .filter((agent) => !childIds.has(agent.id))
          .map((agent) => ({ value: agent.id, label: agent.name })),
      ]
    : undefined

  const facts: Fact[] = [
    {
      label: 'Unit',
      value: withChange(
        unitText(shown),
        canEdit ? (
          <ChangeButton
            label="Change unit"
            disabledReason={shown.parent ? FOLLOWS_PARENT : undefined}
            onClick={() => setPicking('unit')}
          />
        ) : null,
      ),
    },
    {
      label: 'Accountable person',
      value: <AppLink href={personHref(shown.owner.email)}>{personName(shown.owner)}</AppLink>,
    },
  ]
  if (shown.backup || canEdit)
    facts.push({
      label: 'Backup',
      value: withChange(
        shown.backup ? (
          <AppLink href={personHref(shown.backup.email)}>{personName(shown.backup)}</AppLink>
        ) : (
          'No backup'
        ),
        canEdit ? (
          <ChangeButton label="Change backup" onClick={() => setPicking('backup')} />
        ) : null,
      ),
    })
  if (shown.parent || canEdit)
    facts.push({
      label: 'Under',
      value: withChange(
        shown.parent ? (
          <AppLink href={agentHref(shown.parent.id)}>{shown.parent.name}</AppLink>
        ) : (
          'Not under another agent'
        ),
        canEdit ? (
          <ChangeButton
            label="Change the agent it sits under"
            onClick={() => setPicking('parent')}
          />
        ) : null,
      ),
    })
  if (shown.escalation.length > 1)
    facts.push({ label: 'Who answers for it', value: escalationLine(shown.escalation) })

  const error = placeRefusal(save.error)
  return (
    <>
      <FactList facts={facts} label="Where the agent sits" />
      {shown.children.length > 0 && (
        <SidePanelSection title="Agents under it">
          {shown.children.map((child) => (
            <ListRow
              key={child.id}
              href={agentHref(child.id)}
              mark={<AgentAvatar seed={child.id} size={24} />}
              title={child.name}
            />
          ))}
        </SidePanelSection>
      )}
      {canEdit && (
        <>
          <PlacePicker
            open={picking === 'unit'}
            title="Change unit"
            intro="Place the agent in a unit of the directory. This changes where it shows, not who can use it."
            label="Unit"
            placeholder="Search units"
            options={unitOptions}
            loading="Loading units…"
            failed={units.isError}
            empty="The directory has no units yet."
            current={before.unit_path ? unitParam(before.unit_path) : NONE}
            saving={save.isPending}
            error={picking === 'unit' ? error : undefined}
            onRetry={() => void units.refetch()}
            onSave={(value) => submit({ unit_path: value === NONE ? null : unitPathOf(value) })}
            onClose={close}
          />
          <PlacePicker
            open={picking === 'backup'}
            title="Change backup"
            intro="The backup answers for the agent when its owner cannot. Pick one of the agent’s contacts."
            label="Backup"
            placeholder="Search contacts"
            options={backupOptions}
            loading="Loading contacts…"
            failed={contacts.isError}
            empty="The agent has no contacts yet. Add a colleague as a contact first, then make them the backup."
            current={before.backup_user_id ?? NONE}
            saving={save.isPending}
            error={picking === 'backup' ? error : undefined}
            onRetry={() => void contacts.refetch()}
            onSave={(value) => submit({ backup_user_id: value === NONE ? null : value })}
            onClose={close}
          />
          <PlacePicker
            open={picking === 'parent'}
            title="Change the agent it sits under"
            intro="Put the agent under another of your agents. It then follows that agent’s unit."
            label="Under"
            placeholder="Search your agents"
            options={parentOptions}
            loading="Loading your agents…"
            failed={parents.isError}
            empty="You have no other ready agent to put it under."
            current={before.parent_agent_id ?? NONE}
            saving={save.isPending}
            error={picking === 'parent' ? error : undefined}
            onRetry={() => void parents.refetch()}
            onSave={(value) => submit({ parent_agent_id: value === NONE ? null : value })}
            onClose={close}
          />
        </>
      )}
    </>
  )
}
