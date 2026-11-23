import { Button } from '@keboola/design'
import { useState } from 'react'
import { ListRow, Note, ReorderList, SidePanelSection, type ReorderItem } from '../../patterns'
import { toast } from '../../patterns/toast'
import { AGENT_RESPONSIBILITIES_MAX, type AgentResponsibility } from '../people/model'
import { ResponsibilityDialog } from './ResponsibilityDialog'
import { provenance, responsibilitiesRefusal, useResponsibilitiesSave } from './responsibilitiesApi'

type Editing = { index: number } | 'new' | null

export type ProposalSetting = 'conversations' | 'chat_setup'

const PROPOSAL_SETTINGS: Record<ProposalSetting, { name: string; verb: string; href: string }> = {
  conversations: {
    name: 'agent conversations',
    verb: 'are',
    href: '/admin/server-config/server#setting-features-agent-conversations-enabled',
  },
  chat_setup: {
    name: 'agent chat setup',
    verb: 'is',
    href: '/admin/server-config/ai#setting-features-agent-chat-setup',
  },
}

function proposalHint(missing: readonly ProposalSetting[]): string {
  const [only] = missing
  if (only === undefined) return 'Agents cannot propose responsibilities on this instance.'
  if (missing.length === 1) {
    const setting = PROPOSAL_SETTINGS[only]
    return `Agents can propose responsibilities once ${setting.name} ${setting.verb} on.`
  }
  const names = missing.map((setting) => PROPOSAL_SETTINGS[setting].name).join(' and ')
  return `Agents can propose responsibilities once ${names} are on.`
}

export function ResponsibilitiesSection({
  agentId,
  items,
  canEdit,
  canPropose = true,
  isAdmin = false,
  missing = [],
}: {
  agentId: string
  items: readonly AgentResponsibility[]
  canEdit: boolean
  canPropose?: boolean
  isAdmin?: boolean
  missing?: readonly ProposalSetting[]
}) {
  const [editing, setEditing] = useState<Editing>(null)
  const save = useResponsibilitiesSave(agentId)
  const texts = items.map((item) => item.text)
  const submit = (next: string[], said: string) =>
    save.mutate(
      { texts: next, before: texts, said },
      {
        onSuccess: () => setEditing(null),
        onError: (failure) => {
          if (editing === null) toast.error(responsibilitiesRefusal(failure))
        },
      },
    )
  const close = () => {
    save.reset()
    setEditing(null)
  }

  if (!canEdit && items.length === 0) return null

  const reorder: ReorderItem[] = items.map((item, index) => ({
    id: String(index),
    title: item.text,
    end: provenance(item),
    menu: [
      { label: 'Edit', onSelect: () => setEditing({ index }) },
      {
        label: 'Remove',
        onSelect: () =>
          submit(
            texts.filter((_, at) => at !== index),
            'Responsibility removed.',
          ),
      },
    ],
  }))
  const current = typeof editing === 'object' && editing ? (texts[editing.index] ?? null) : null

  return (
    <SidePanelSection title="Responsibilities">
      {canEdit ? (
        <>
          {canPropose ? null : (
            <Note
              tone="neutral"
              action={
                isAdmin && missing[0]
                  ? { label: 'Open settings', href: PROPOSAL_SETTINGS[missing[0]].href }
                  : undefined
              }
            >
              {proposalHint(missing)}
            </Note>
          )}
          <ReorderList
            label="Responsibilities"
            items={reorder}
            empty="It has no responsibilities yet. Add what it answers for, or let it propose them."
            onMove={(from, to) => {
              const next = [...texts]
              const [moved] = next.splice(from, 1)
              if (moved !== undefined) next.splice(to, 0, moved)
              submit(next, 'Order saved.')
            }}
          />
          <Button
            variant="inline"
            size="small"
            disabled={items.length >= AGENT_RESPONSIBILITIES_MAX}
            disabledReason={
              items.length >= AGENT_RESPONSIBILITIES_MAX
                ? `An agent has at most ${AGENT_RESPONSIBILITIES_MAX} responsibilities.`
                : undefined
            }
            onClick={() => setEditing('new')}
          >
            Add responsibility
          </Button>
          <ResponsibilityDialog
            key={editing === null ? 'closed' : editing === 'new' ? 'new' : editing.index}
            open={editing !== null}
            current={current}
            saving={save.isPending}
            error={save.error ? responsibilitiesRefusal(save.error) : undefined}
            onSave={(text) => {
              if (editing === 'new') submit([...texts, text], 'Responsibility added.')
              else if (editing)
                submit(
                  texts.map((existing, at) => (at === editing.index ? text : existing)),
                  'Responsibility saved.',
                )
            }}
            onClose={close}
          />
        </>
      ) : (
        items.map((item, index) => (
          <ListRow key={index} interactive={false} title={item.text} sub={provenance(item)} />
        ))
      )}
    </SidePanelSection>
  )
}
