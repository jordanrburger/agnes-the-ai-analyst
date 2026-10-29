import { Button, Tooltip, TooltipProvider } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ConfirmAction, StateView, type OverflowMenuItem } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import type { BuilderShellProps } from '../../patterns/BuilderShell'
import type { LeaveCopy } from '../../patterns/leaveGuard'
import { toast } from '../../patterns/toast'
import { agentStatus, agentStatusLabel } from '../agents-list/model'
import { SaveTemplateDialog, saveTemplateProblem } from '../agents-list/SaveTemplateDialog'
import { ShareDialog } from '../share-dialog/ShareDialog'
import { agentBuilderApi } from './api'
import { ConfigPane } from './ConfigPane'
import { plannedSurfaces } from './ingredients'
import {
  displayName,
  isSharedOrWaiting,
  sharingChip,
  sharingTip,
  type BuilderAgent,
  type IndexRow,
} from './model'
import { useAgentBuilder, type BuilderSearch } from './useAgentBuilder'
import { useIngredientSections } from './useIngredientSections'

const BACK = { href: '/agents', label: 'All agents' }

function leaveCopy(isNew: boolean, name: string): LeaveCopy {
  return isNew
    ? {
        title: 'Discard this agent?',
        body: 'It has not been saved. What you entered will be lost.',
        confirmLabel: 'Discard',
        cancelLabel: 'Keep building',
      }
    : {
        title: 'Leave without saving?',
        body: `Your changes to “${name || 'this agent'}” will be discarded.`,
        confirmLabel: 'Discard changes',
        cancelLabel: 'Keep editing',
      }
}

function headerStatus(row: IndexRow | null, agent: BuilderAgent) {
  if (!row) return { label: agent.status === 'ready' ? 'Ready' : 'Draft', tone: 'draft' as const }
  return { label: agentStatusLabel(row), tone: agentStatus(row).tone }
}

function ShareButton({ row, onClick }: { row: IndexRow | null; onClick: () => void }) {
  const chip = sharingChip(row ?? undefined)
  const tip = sharingTip(row ?? undefined)
  return (
    <TooltipProvider>
      <Tooltip tooltip={tip} placement="bottom">
        <Button variant="secondary" aria-label={`Share. ${chip}. ${tip}`} onClick={onClick}>
          Share · {chip}
        </Button>
      </Tooltip>
    </TooltipProvider>
  )
}

export function useAgentBuilderShell(
  api: ApiClient,
  search: BuilderSearch,
  isAdmin: boolean,
): BuilderShellProps {
  const builder = useAgentBuilder(api, search)
  const queryClient = useQueryClient()
  const [sharing, setSharing] = useState(false)
  const [templating, setTemplating] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const client = agentBuilderApi(api)
  const ready = builder.load.kind === 'ready' ? builder.load : null
  const ingredients = useIngredientSections(api, {
    agent: ready?.agent ?? null,
    row: ready?.row ?? null,
    context: ready?.context ?? null,
    isNew: builder.isNew,
    readOnly: !builder.editable,
    onEdit: builder.edit,
  })
  const saveTemplate = useMutation({
    mutationFn: async (draft: { name: string; description: string }) => {
      if (builder.load.kind !== 'ready') throw new Error('not loaded')
      if (builder.dirty && !(await builder.save()))
        throw new Error('Your changes could not be saved, so the template wasn’t made. Try again.')
      return client.saveTemplate(builder.load.agent.id, draft)
    },
    onSuccess: (_saved, draft) => {
      setTemplating(false)
      void queryClient.invalidateQueries({ queryKey: ['agent-templates'] })
      toast.success(
        `Saved “${draft.name}” as a template. Only you can use it until you share it from Templates.`,
      )
    },
  })

  if (builder.load.kind !== 'ready') {
    return {
      header: { title: 'Agent', back: BACK },
      configLabel: 'Configuration',
      config: null,
      chatLabel: 'Build',
      chat: null,
      blocked:
        builder.load.kind === 'failed'
          ? { message: builder.load.message, action: { label: 'All agents', href: '/agents' } }
          : undefined,
      ...(builder.load.kind === 'loading'
        ? { config: <StateView state="loading" message="Loading agent…" /> }
        : {}),
    }
  }

  const { agent, row } = builder.load
  const { isNew, editable, saving } = builder
  const name = displayName(agent, isNew ? 'New agent' : 'Untitled')
  const owner = isNew || row?.ownership.kind === 'mine'
  const canShare =
    owner && !isNew && (agent.status === 'ready' || isSharedOrWaiting(row ?? undefined))
  const blocker = builder.readyBlocker

  const markReady = (
    <Button
      variant={isNew ? 'primary' : 'secondary'}
      disabled={saving || !!blocker}
      title={blocker ?? undefined}
      onClick={builder.toggleStatus}
    >
      Mark ready
    </Button>
  )
  const saveButton = isNew ? (
    <Button variant="secondary" disabled={saving} onClick={() => void builder.save()}>
      {saving ? 'Saving…' : 'Save draft'}
    </Button>
  ) : (
    <Button
      disabled={saving || !builder.dirty}
      title={
        builder.dirty
          ? 'Save your changes to this agent'
          : 'Nothing to save. Lists like Schedules and Triggers apply each change right away.'
      }
      onClick={() => void builder.save()}
    >
      {saving ? 'Saving…' : 'Save'}
    </Button>
  )
  const draftShared = agent.status === 'draft' && canShare

  const menu: OverflowMenuItem[] = isNew
    ? []
    : [
        ...(owner && !agent.is_default
          ? [{ label: 'Save as template…', onSelect: () => setTemplating(true) }]
          : []),
        { label: 'Agent panel', href: `/agents?open=${encodeURIComponent(agent.id)}` },
        ...(draftShared && !blocker
          ? [{ label: 'Mark ready', onSelect: builder.toggleStatus }]
          : []),
        ...(agent.status === 'ready' && !isSharedOrWaiting(row ?? undefined)
          ? [{ label: 'Revert to draft', onSelect: builder.toggleStatus }]
          : []),
        ...(!agent.is_default
          ? [{ label: 'Delete', danger: true, onSelect: () => setDeleting(true) }]
          : []),
      ]

  const header: BuilderShellProps['header'] = {
    title: name,
    back: { href: builder.exit, label: BACK.label },
    mark: isNew ? undefined : <AgentAvatar seed={agent.id} size={32} kind="named" />,
    status: headerStatus(row, agent),
    subtitle: !editable
      ? row?.ownership.owner_name
        ? `Owned by ${row.ownership.owner_name}`
        : 'Shared with you'
      : builder.dirty && !isNew
        ? 'Unsaved changes'
        : undefined,
    ...(editable
      ? isNew
        ? { secondaryAction: saveButton, primaryAction: markReady }
        : {
            secondaryAction: canShare ? (
              <ShareButton row={row} onClick={() => setSharing(true)} />
            ) : agent.status === 'draft' ? (
              markReady
            ) : undefined,
            primaryAction: saveButton,
            menu,
            menuLabel: `More actions for ${name}`,
          }
      : {}),
  }

  const dialogs = (
    <>
      {sharing && (
        <ShareDialog
          api={api}
          request={{
            resourceType: 'agent',
            resourceId: agent.id,
            title: name,
            approvalRequired: row?.sharing?.approval_required ?? false,
            draft: agent.status !== 'ready',
            isAdmin,
          }}
          onClose={() => setSharing(false)}
          onSaved={() => void builder.refreshSharing()}
          onDeclinesSeen={() => void builder.refreshSharing()}
          onMarkedReady={() => void builder.refreshSharing()}
        />
      )}
      <SaveTemplateDialog
        open={templating}
        agentName={name}
        agentRole={agent.role}
        editHref={`/agents/build?open=${encodeURIComponent(agent.id)}&section=identity`}
        busy={saveTemplate.isPending}
        problem={saveTemplate.error ? saveTemplateProblem(saveTemplate.error) : null}
        onCancel={() => {
          setTemplating(false)
          saveTemplate.reset()
        }}
        onSave={(draft) => saveTemplate.mutate(draft)}
      />
      <ConfirmAction
        open={deleting}
        title={`Delete “${displayName(agent, 'Untitled')}”?`}
        body={builder.deleteBody}
        confirmLabel="Delete"
        busy={builder.deleting}
        onCancel={() => setDeleting(false)}
        onConfirm={builder.remove}
      />
    </>
  )

  return {
    header,
    configLabel: 'Configuration',
    configHint: 'what this agent is, editable by hand',
    config: (
      <ConfigPane
        agent={agent}
        isNew={isNew}
        readOnly={!editable}
        moreOpenByDefault={(isAdmin && !isNew) || plannedSurfaces(agent.surfaces) > 0}
        onEdit={builder.edit}
        sections={ingredients.sections}
        moreSections={ingredients.moreSections}
      >
        {dialogs}
      </ConfigPane>
    ),
    dirty: builder.dirty,
    leave: leaveCopy(isNew, agent.name.trim()),
    chatLabel: 'Build',
    chat: <StateView state="empty" message="The builder conversation comes in the next slice." />,
  }
}
