import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { humanError } from '../../../api/errorMessages'
import { OutcomeView, StateView } from '../../../patterns'
import { AgentAvatar } from '../../../patterns/AgentAvatar'
import { pluralize } from '../../../patterns/pluralize'
import { PEOPLE_KEY } from '../../people/api'
import { CAPABILITIES_KEY, capabilitiesApi, myCapabilitiesKey } from '../../people/capabilitiesApi'
import { CapabilityDialog } from '../../people/CapabilityDialog'
import { holderName, personHref, type CapabilityOut } from '../../people/model'
import type { NotificationItem } from '../api'
import { InboxMark } from '../InboxMark'
import { currentBrand } from '../../../brand'

export interface CapabilityProposalPanelProps {
  item: NotificationItem
  capabilityId: string
  onOpenPage: (item: NotificationItem, href: string) => void
}

export function proposalLine(capability: CapabilityOut): string | null {
  if (capability.state === 'proposed') return null
  if (capability.state === 'dismissed')
    return `Dismissed. ${currentBrand().full} proposes it again only once twice as many people have confirmed it.`
  if (capability.state === 'retired') return 'Retired. It is no longer on your card.'
  return `${capability.name} is on your card now.`
}

function proposalTitle(capability: CapabilityOut): string {
  const who = capability.holder.kind === 'agent' ? holderName(capability.holder) : 'you'
  return `People confirmed ${who} helped with ${capability.name}`
}

export function CapabilityProposalPanel({
  item,
  capabilityId,
  onOpenPage,
}: CapabilityProposalPanelProps) {
  const queryClient = useQueryClient()
  const [renaming, setRenaming] = useState(false)
  const mine = useQuery({
    queryKey: myCapabilitiesKey,
    queryFn: capabilitiesApi.mine,
    retry: false,
  })
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: CAPABILITIES_KEY })
    void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
    void queryClient.invalidateQueries({ queryKey: ['notifications'] })
  }
  const decide = useMutation({
    mutationFn: (add: boolean) =>
      add
        ? capabilitiesApi.update(capabilityId, { accept: true })
        : capabilitiesApi.retire(capabilityId),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: refresh,
  })

  if (mine.isPending) return <StateView state="loading" message="Loading the proposal…" />
  if (mine.isError)
    return (
      <StateView
        state="failed"
        message="The proposal couldn’t be loaded."
        action={
          <Button size="small" variant="secondary" onClick={() => void mine.refetch()}>
            Try again
          </Button>
        }
      />
    )
  const capability =
    decide.data ?? mine.data.data.find((entry) => entry.id === capabilityId) ?? null
  if (!capability)
    return <StateView state="not_found" message="This proposal is no longer available." />

  const open = capability.state === 'proposed'
  const busy = decide.isPending
  const holder = capability.holder
  return (
    <>
      <OutcomeView
        mark={
          holder.kind === 'agent' && holder.agent ? (
            <AgentAvatar seed={holder.agent.id} size={64} />
          ) : (
            <InboxMark
              kind="capability_proposal"
              size={44}
              classic={{ size: 64, glyph: 28, radius: 16 }}
            />
          )
        }
        title={proposalTitle(capability)}
        description={
          capability.confirmations > 0
            ? `${pluralize(capability.confirmations, 'person', 'people')} confirmed this.`
            : 'Add it as a Capability, rename it, or dismiss it.'
        }
        actions={
          open ? (
            <>
              <Button variant="primary" disabled={busy} onClick={() => decide.mutate(true)}>
                Add
              </Button>
              <Button variant="secondary" disabled={busy} onClick={() => setRenaming(true)}>
                Rename
              </Button>
              <Button variant="secondary" disabled={busy} onClick={() => decide.mutate(false)}>
                Dismiss
              </Button>
            </>
          ) : (
            <Button
              variant="secondary"
              onClick={() => onOpenPage(item, personHref(holder.accountable.email))}
            >
              Open your card
            </Button>
          )
        }
        footnote={
          decide.isError ? humanError(decide.error) : (proposalLine(capability) ?? undefined)
        }
      />
      {renaming && (
        <CapabilityDialog
          mode={{ kind: 'accept', capability }}
          agents={[]}
          onClose={() => setRenaming(false)}
        />
      )}
    </>
  )
}
