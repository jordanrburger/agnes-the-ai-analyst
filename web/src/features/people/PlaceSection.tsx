import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useState, type ReactNode } from 'react'
import { AppLink, FactList, ListRow, SidePanelSection, type Fact } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { guardOn } from '../../bootstrap'
import { peopleApi, unitsKey } from './api'
import { BackupPersonDialog } from './BackupPersonDialog'
import {
  agentHref,
  agentLedUnits,
  escalationLine,
  flattenUnits,
  isAgentLed,
  personHref,
  personName,
  unitHref,
  unitLabel,
  unitParam,
  unitPathOf,
  type AgentAccountability,
  type UnitNode,
} from './model'
import { LeadsUnitDialog } from './LeadsUnitDialog'
import { NONE, PlacePicker, type PlaceOption } from './PlacePicker'
import { QuickFilterRows } from './QuickFilter'
import {
  placeApi,
  placeKeys,
  placeOf,
  placeRefusal,
  usePlaceSave,
  type AgentContact,
  type PlacePatch,
} from './placeApi'

export interface PlaceSectionProps {
  agentId: string
  accountability: AgentAccountability
  canEdit: boolean
  isAdmin?: boolean
}

type Picking = 'unit' | 'backup' | 'parent' | 'leads' | null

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

function leadOf(
  accountability: AgentAccountability,
  units: readonly UnitNode[] | undefined,
): string | undefined {
  const path = accountability.unit_path
  if (!path || !units) return undefined
  const wanted = unitParam(path)
  return agentLedUnits(units).find((unit) => unitParam(unit.unit_path) === wanted)?.lead?.name
}

function unitText(accountability: AgentAccountability, lead?: string): string {
  const label = unitLabel(accountability.unit_path)
  if (!label) return 'No unit'
  if (accountability.unit_source === 'agent_led') {
    const follows = lead ?? accountability.parent?.name
    return follows ? `${label} · follows ${follows}` : label
  }
  if (accountability.unit_source === 'owner') return `Owner’s unit · ${label}`
  if (accountability.unit_source === 'parent' && accountability.parent)
    return `${label} · follows ${accountability.parent.name}`
  return label
}

export function PlaceSection({
  agentId,
  accountability,
  canEdit,
  isAdmin = false,
}: PlaceSectionProps) {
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
    enabled: picking === 'unit' || shown.unit_source === 'agent_led',
  })
  const contactsOn = guardOn('agent_topics')
  const contacts = useQuery({
    queryKey: placeKeys.contacts(agentId),
    queryFn: () => placeApi.contacts(agentId),
    enabled: canEdit && contactsOn,
  })
  const [pickedBackup, setPickedBackup] = useState<AgentContact | null>(null)
  const backupPeople = useMemo(
    () => (contactsOn ? contacts.data : pickedBackup ? [pickedBackup] : undefined),
    [contactsOn, contacts.data, pickedBackup],
  )
  const parents = useQuery({
    queryKey: placeKeys.parents(agentId),
    queryFn: () => placeApi.parents(agentId),
    enabled: canEdit,
  })

  const names = useMemo(
    () => ({
      agents: new Map((parents.data ?? []).map((agent) => [agent.id, agent.name])),
      people: new Map((backupPeople ?? []).map((person) => [person.user_id, person])),
    }),
    [parents.data, backupPeople],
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
        ...flattenUnits(units.data.units)
          .filter((unit) => !isAgentLed(unit))
          .map((unit) => ({
            value: unitParam(unit.unit_path),
            label: unitLabel(unit.unit_path),
          })),
      ]
    : undefined
  const backupOptions: PlaceOption[] | undefined = backupPeople
    ? [
        { value: NONE, label: 'No backup' },
        ...(shown.backup?.user_id &&
        !backupPeople.some((person) => person.user_id === shown.backup?.user_id)
          ? [{ value: shown.backup.user_id, label: personName(shown.backup) }]
          : []),
        ...backupPeople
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
        unitText(shown, leadOf(shown, units.data?.units)),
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
  const leads = shown.leads_unit ?? null
  if (leads || canEdit)
    facts.push({
      label: 'Leads unit',
      value: withChange(
        leads ? <AppLink href={unitHref(leads.unit_path)}>{leads.name}</AppLink> : 'No unit led',
        canEdit ? (
          <ChangeButton label="Change the unit it leads" onClick={() => setPicking('leads')} />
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
          <QuickFilterRows
            rows={shown.children}
            noun={{ one: 'agent', other: 'agents' }}
            searchText={(child) => child.name}
            nothingFound="No agent under it matches your search."
          >
            {(visible) =>
              visible.map((child) => (
                <ListRow
                  key={child.id}
                  href={agentHref(child.id)}
                  mark={<AgentAvatar seed={child.id} size={24} />}
                  title={child.name}
                />
              ))
            }
          </QuickFilterRows>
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
            empty={
              isAdmin
                ? 'The directory has no units yet. Import the directory to add them.'
                : 'The directory has no units yet. Units come from the directory an admin imports in Admin → Directory.'
            }
            emptyAction={
              isAdmin ? (
                <Button asChild variant="secondary" size="small">
                  <AppLink href="/admin/directory">Open Admin → Directory</AppLink>
                </Button>
              ) : undefined
            }
            current={before.unit_path ? unitParam(before.unit_path) : NONE}
            saving={save.isPending}
            error={picking === 'unit' ? error : undefined}
            onRetry={() => void units.refetch()}
            onSave={(value) => submit({ unit_path: value === NONE ? null : unitPathOf(value) })}
            onClose={close}
          />
          {contactsOn ? (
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
          ) : (
            <BackupPersonDialog
              open={picking === 'backup'}
              ownerUserId={shown.owner.user_id ?? ''}
              current={
                shown.backup?.user_id
                  ? {
                      user_id: shown.backup.user_id,
                      email: shown.backup.email,
                      name: shown.backup.name,
                    }
                  : null
              }
              saving={save.isPending}
              error={picking === 'backup' ? error : undefined}
              onSave={(person) => {
                setPickedBackup(person)
                submit({ backup_user_id: person?.user_id ?? null })
              }}
              onClose={close}
            />
          )}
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
          <LeadsUnitDialog
            key={picking === 'leads' ? 'open' : 'closed'}
            open={picking === 'leads'}
            current={before.leads_unit}
            saving={save.isPending}
            error={picking === 'leads' ? save.error : undefined}
            message={picking === 'leads' ? error : undefined}
            onSave={(name) => submit({ leads_unit: name })}
            onClose={close}
          />
        </>
      )}
    </>
  )
}
