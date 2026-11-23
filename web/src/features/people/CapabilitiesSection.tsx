import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient, type UseQueryResult } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { humanError } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import {
  ConfirmAction,
  InfoTip,
  ListRow,
  Note,
  OverflowMenu,
  StateView,
  StatusMark,
  type DetailSection,
} from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { PEOPLE_KEY } from './api'
import { CAPABILITIES_KEY, capabilitiesApi, myCapabilitiesKey } from './capabilitiesApi'
import type { CapabilityDialogMode } from './CapabilityDialog'
import {
  firstName,
  holderName,
  listedCapabilities,
  proposedCapabilities,
  type CapabilityList,
  type CapabilityOut,
  type DirectoryPerson,
} from './model'
import { QuickFilterRows } from './QuickFilter'

export type MyCapabilitiesQuery = UseQueryResult<CapabilityList>

export function useMyCapabilities(enabled: boolean): MyCapabilitiesQuery {
  return useQuery({
    queryKey: myCapabilitiesKey,
    queryFn: capabilitiesApi.mine,
    enabled,
    retry: false,
  })
}

export function capabilitiesOff(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 409 || error.status === 404)
}

export function confirmedWords(count: number): string {
  return `Confirmed by ${pluralize(count, 'person', 'people')}`
}

export const DECLARED_WORDS = 'Declared, not yet confirmed by anyone'

function stateWords(capability: CapabilityOut): string | null {
  if (capability.state === 'confirmed') return confirmedWords(capability.confirmations)
  if (capability.state === 'declared') return DECLARED_WORDS
  return null
}

function rowSub(capability: CapabilityOut, own: boolean): ReactNode {
  const parts = [
    own && capability.holder.kind === 'agent' && capability.holder.agent
      ? `Your agent ${capability.holder.agent.name}`
      : null,
    stateWords(capability),
    own && capability.topic?.name ? `Topic: ${capability.topic.name}` : null,
  ]
  const text = parts.filter(Boolean).join(' · ')
  if (capability.state !== 'stale') return text || undefined
  return (
    <>
      <StatusMark quiet tone="paused" label="Stale" />
      {text ? ` · ${text}` : null}
    </>
  )
}

function useInvalidate() {
  const queryClient = useQueryClient()
  return () => {
    void queryClient.invalidateQueries({ queryKey: CAPABILITIES_KEY })
    void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
    void queryClient.invalidateQueries({ queryKey: ['notifications'] })
  }
}

interface RowsProps {
  items: readonly CapabilityOut[]
  own: boolean
  onEdit?: (capability: CapabilityOut) => void
  onRetire?: (capability: CapabilityOut) => void
}

const CAPABILITIES = { one: 'capability', other: 'capabilities' }

function capabilityText(capability: CapabilityOut): string[] {
  return [
    capability.name,
    capability.description ?? '',
    capability.topic?.name ?? '',
    capability.holder.kind === 'agent' ? holderName(capability.holder) : '',
  ]
}

function CapabilityRows({ items, own, onEdit, onRetire }: RowsProps) {
  return (
    <QuickFilterRows
      rows={items}
      noun={CAPABILITIES}
      searchText={capabilityText}
      nothingFound="No capability matches your search."
    >
      {(visible) =>
        visible.map((capability) => (
          <ListRow
            key={capability.id}
            interactive={false}
            title={capability.name}
            sub={rowSub(capability, own)}
            note={capability.description ?? undefined}
            tooltip={capability.description ?? undefined}
            action={
              own && capability.mine && onEdit && onRetire ? (
                <OverflowMenu
                  variant="invisible"
                  label={`More for ${capability.name}`}
                  items={[
                    { label: 'Edit', onSelect: () => onEdit(capability) },
                    { label: 'Retire', danger: true, onSelect: () => onRetire(capability) },
                  ]}
                />
              ) : undefined
            }
          />
        ))
      }
    </QuickFilterRows>
  )
}

function proposalHeading(capability: CapabilityOut): string {
  const who = capability.holder.kind === 'agent' ? holderName(capability.holder) : 'you'
  return `People confirmed ${who} helped with ${capability.name}`
}

function proposalDetail(capability: CapabilityOut): string | undefined {
  return capability.confirmations > 0
    ? `${pluralize(capability.confirmations, 'person', 'people')} confirmed this.`
    : undefined
}

function Proposals({
  items,
  onRename,
}: {
  items: readonly CapabilityOut[]
  onRename: (capability: CapabilityOut) => void
}) {
  const invalidate = useInvalidate()
  const add = useMutation({
    mutationFn: (capability: CapabilityOut) =>
      capabilitiesApi.update(capability.id, { accept: true }),
    meta: { success: 'Capability added to your card.' },
    onSuccess: invalidate,
  })
  const dismiss = useMutation({
    mutationFn: (capability: CapabilityOut) => capabilitiesApi.retire(capability.id),
    meta: { success: 'Proposal dismissed.' },
    onSuccess: invalidate,
  })
  if (items.length === 0) return null
  const [only] = items
  if (items.length === 1 && only)
    return (
      <Note
        tone="neutral"
        heading={proposalHeading(only)}
        actions={[
          { label: 'Add', onClick: () => add.mutate(only) },
          { label: 'Rename', onClick: () => onRename(only) },
        ]}
        dismissLabel="Dismiss"
        onDismiss={() => dismiss.mutate(only)}
      >
        {proposalDetail(only) ?? 'Add it to your card, rename it, or dismiss it.'}
      </Note>
    )
  return (
    <Note
      items={items.map((capability) => ({
        id: capability.id,
        tone: 'neutral' as const,
        title: proposalHeading(capability),
        detail: proposalDetail(capability),
        action: { label: 'Add', onClick: () => add.mutate(capability) },
        dismissLabel: 'Dismiss',
        onDismiss: () => dismiss.mutate(capability),
      }))}
    />
  )
}

function OwnCapabilities({
  items,
  onDialog,
}: {
  items: readonly CapabilityOut[]
  onDialog: (mode: CapabilityDialogMode) => void
}) {
  const invalidate = useInvalidate()
  const [retiring, setRetiring] = useState<CapabilityOut | null>(null)
  const retire = useMutation({
    mutationFn: (capability: CapabilityOut) => capabilitiesApi.retire(capability.id),
    meta: { success: 'Capability retired.', errorShownInline: true },
    onSuccess: () => {
      setRetiring(null)
      invalidate()
    },
  })
  const listed = listedCapabilities(items)
  const proposals = proposedCapabilities(items)
  return (
    <>
      <Proposals
        items={proposals}
        onRename={(capability) => onDialog({ kind: 'accept', capability })}
      />
      {listed.length > 0 ? (
        <CapabilityRows
          items={listed}
          own
          onEdit={(capability) => onDialog({ kind: 'edit', capability })}
          onRetire={(capability) => {
            retire.reset()
            setRetiring(capability)
          }}
        />
      ) : proposals.length === 0 ? (
        <StateView
          state="empty"
          message="No capabilities yet"
          action={
            <Button variant="inline" onClick={() => onDialog({ kind: 'declare' })}>
              Declare one
            </Button>
          }
        />
      ) : null}
      <ConfirmAction
        open={retiring !== null}
        title={retiring ? `Retire ${retiring.name}?` : 'Retire capability?'}
        body="It leaves your card and People search. The people who confirmed it are not told."
        confirmLabel="Retire"
        busyLabel="Retiring…"
        tone="danger"
        busy={retire.isPending}
        error={retire.isError ? humanError(retire.error) : undefined}
        onCancel={() => setRetiring(null)}
        onConfirm={() => retiring && retire.mutate(retiring)}
      />
    </>
  )
}

const CONFIRMED_MEANS = 'Confirmed means someone who received the work said it helped.'

function helpText(person: DirectoryPerson): string {
  const who = person.is_self ? 'you or your agents' : firstName(person)
  return `What ${who} can be asked for. ${CONFIRMED_MEANS}`
}

export interface CapabilitiesSectionProps {
  person: DirectoryPerson
  mine?: MyCapabilitiesQuery
  onDialog?: (mode: CapabilityDialogMode) => void
}

export function capabilitiesSection({
  person,
  mine,
  onDialog,
}: CapabilitiesSectionProps): DetailSection | null {
  const base = {
    id: 'capabilities',
    title: 'Capabilities',
    frame: false,
    badges: <InfoTip label="About Capabilities">{helpText(person)}</InfoTip>,
  }
  if (!person.is_self || !mine || !onDialog) {
    const listed = listedCapabilities(person.capabilities ?? [])
    if (listed.length === 0) return null
    return { ...base, body: <CapabilityRows items={listed} own={false} /> }
  }
  if (mine.isPending || (mine.isError && capabilitiesOff(mine.error))) return null
  if (mine.isError)
    return {
      ...base,
      body: (
        <StateView
          state="failed"
          message={`Your capabilities could not be loaded. ${humanError(mine.error)}`}
          action={
            <Button variant="secondary" onClick={() => void mine.refetch()}>
              Try again
            </Button>
          }
        />
      ),
    }
  const items = mine.data.data
  const empty = listedCapabilities(items).length === 0 && proposedCapabilities(items).length === 0
  return {
    ...base,
    actions: empty ? undefined : (
      <Button variant="secondary" size="small" onClick={() => onDialog({ kind: 'declare' })}>
        Declare a capability
      </Button>
    ),
    body: <OwnCapabilities items={items} onDialog={onDialog} />,
  }
}
