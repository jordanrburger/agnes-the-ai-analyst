import { Button, Tooltip, TooltipProvider } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { useEffect, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import {
  ConfirmAction,
  LoadFailed,
  StateView,
  StatusMark,
  type DetailPageProps,
  type OverflowMenuItem,
} from '../../patterns'
import { Share2 } from '@keboola/design/icons'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import type { BuilderShellProps } from '../../patterns/BuilderShell'
import type { LeaveCopy } from '../../patterns/leaveGuard'
import { toast } from '../../patterns/toast'
import { computersAvailable, computersApi } from '../computers/api'
import { agentStatus, agentStatusLabel } from '../agents-list/model'
import { SaveTemplateDialog, saveTemplateProblem } from '../agents-list/SaveTemplateDialog'
import { AgentPane } from '../chat/AgentPane'
import { ShareDialog } from '../share-dialog/ShareDialog'
import type { AboutInfo } from './aboutModel'
import { agentBuilderApi } from './api'
import { BuildPane } from './BuildPane'
import { ChannelsSection } from './ChannelsSection'
import { AutonomySections, sectionId } from './AutonomySections'
import { AUTONOMY_KEYS, partialSaveToast } from './autonomyModel'
import { BoundariesSection } from './BoundariesSection'
import { AddressField, ConfigPane } from './ConfigPane'
import { IdentitySection } from './IdentitySection'
import { SettingsGroup } from './SettingsGroup'
import { plannedSurfaces } from './ingredients'
import { InstructionHistorySection } from './InstructionHistorySection'
import { LeadTabs, type LeadTab } from './LeadTabs'
import {
  displayName,
  isSharedOrWaiting,
  sharingChip,
  sharingChips,
  type ShareChip,
  sharingTip,
  type BuilderAgent,
  type IndexRow,
} from './model'
import { PreviewPane } from './PreviewPane'
import { SchedulesSection } from './SchedulesSection'
import { StandingSection } from './StandingSection'
import { RECIPIENT_NOTE, useAboutPage } from './useAboutPage'
import { useAgentBuilder, type BuilderSearch } from './useAgentBuilder'
import { useAutonomy, type AutonomyTarget } from './useAutonomy'
import { useHiddenSection } from './useHiddenSection'
import { ActionPolicySection } from './ActionPolicySection'
import { InstructionsArtifactSection, instructionsHidden } from './InstructionsArtifactSection'
import { SharedApprovalsSection } from './SharedApprovalsSection'
import { SpendingSection } from './SpendingSection'
import { VoiceSection } from './VoiceSection'
import { moreKey, useMoreWork } from './useMoreWork'
import { useBuilderVoice } from './useBuilderVoice'
import { focusField } from './useBuilderSchedules'
import { isCoreSection, linkedSection, SectionLinkContext } from './sectionLink'
import { channelsHidden } from './channels'
import { historyHidden } from './instructionHistory'
import { useBuilderPreview } from './useBuilderPreview'
import { useIngredientSections } from './useIngredientSections'
import { useScheduleTemplate } from './useScheduleTemplate'

const BACK = { href: '/agents', label: 'All agents' }
const AUTOSAVE_MS = 1200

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

const CHIP_MARK = { declined: 'stopped', waiting: 'draft' } as const

function ShareChipView({ chip }: { chip: ShareChip }) {
  if (chip.tone === 'declined' || chip.tone === 'waiting')
    return <StatusMark tone={CHIP_MARK[chip.tone]} label={chip.label} />
  return <span className="tw:text-muted-foreground">{chip.label}</span>
}

function ShareButton({ row, onClick }: { row: IndexRow | null; onClick: () => void }) {
  const chips = sharingChips(row ?? undefined)
  const tip = sharingTip(row ?? undefined)
  return (
    <TooltipProvider>
      <Tooltip tooltip={tip} placement="bottom">
        <Button
          variant="secondary"
          aria-label={`Share. ${sharingChip(row ?? undefined)}. ${tip}`}
          onClick={onClick}
        >
          <Share2 aria-hidden />
          Share
          {chips.map((chip) => (
            <ShareChipView key={chip.label} chip={chip} />
          ))}
        </Button>
      </Tooltip>
    </TooltipProvider>
  )
}

export interface AgentBuilderView {
  shell: BuilderShellProps
  about: DetailPageProps<AboutInfo> | null
}

const previewNote = (isNew: boolean) =>
  isNew
    ? 'A real session with this agent. Your first message saves it as a draft.'
    : 'A real session with this agent, using the configuration on the right.'

export function useAgentBuilderShell(
  api: ApiClient,
  search: BuilderSearch,
  isAdmin: boolean,
  mode: 'builder' | 'settings' = 'builder',
): AgentBuilderView {
  const settingsMode = mode === 'settings'
  const afterCreate = useRef<(created: BuilderAgent) => Promise<unknown>>(async () => undefined)
  const moreOpenNow = useRef(false)
  const dropFiles = useRef<((files: File[]) => void) | null>(null)
  const builder = useAgentBuilder(api, search, {
    onCreated: (created) => afterCreate.current(created),
  })
  const scheduleTemplate = useScheduleTemplate(
    api,
    builder.load.kind === 'ready' ? builder.load.context : undefined,
    builder.isNew,
  )
  useEffect(() => {
    afterCreate.current = (created) => {
      setMoreChoice({ id: created.id, open: moreOpenNow.current })
      return scheduleTemplate.onCreated(created)
    }
  })
  const queryClient = useQueryClient()
  const [sharing, setSharing] = useState(false)
  const [templating, setTemplating] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const client = agentBuilderApi(api)
  const ready = builder.load.kind === 'ready' ? builder.load : null
  const recipient = !!ready && !builder.editable && !builder.isNew
  const readyId = ready?.agent.id ?? null
  const wantsInstructions =
    search.focus === 'instructions' ||
    search.section === 'identity' ||
    (search.focus === 'prompt' && !search.schedule && !search.newSchedule)
  const scrolledFor = useRef<string | null>(null)
  const scrollSection = search.schedule || search.newSchedule ? null : linkedSection(search.section)
  useEffect(() => {
    const scrollKey = `${readyId}:${scrollSection}`
    if (!readyId || !scrollSection || scrolledFor.current === scrollKey) return
    scrolledFor.current = scrollKey
    let moved = false
    const mark = () => {
      moved = true
    }
    const events = ['wheel', 'touchmove', 'keydown'] as const
    for (const event of events) window.addEventListener(event, mark, { once: true, passive: true })
    const bring = (smooth: boolean) => {
      if (moved) return
      document.getElementById(sectionId(scrollSection))?.scrollIntoView({
        block: 'start',
        behavior:
          smooth && !window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
            ? 'smooth'
            : 'auto',
      })
    }
    requestAnimationFrame(() => bring(true))
    const timers = [600, 1500].map((ms) => window.setTimeout(() => bring(false), ms))
    return () => {
      for (const timer of timers) window.clearTimeout(timer)
      for (const event of events) window.removeEventListener(event, mark)
    }
  }, [readyId, scrollSection])
  const focusedFor = useRef<string | null>(null)
  useEffect(() => {
    if (!readyId || recipient || !wantsInstructions || focusedFor.current === readyId) return
    focusedFor.current = readyId
    const field = () =>
      document.querySelector<HTMLTextAreaElement>('textarea[data-ag-field="instructions"]')
    focusField(field)
    requestAnimationFrame(() => {
      const box = field()
      box?.setSelectionRange(box.value.length, box.value.length)
    })
  }, [readyId, recipient, wantsInstructions])
  const preview = useBuilderPreview(api, builder, recipient)
  const about = useAboutPage(
    api,
    recipient && ready
      ? {
          agent: ready.agent,
          row: ready.row,
          context: ready.context,
          status: headerStatus(ready.row, ready.agent),
        }
      : null,
    preview,
  )
  const navigate = useNavigate()
  const [focusKey, setFocusKey] = useState(0)
  const tab: LeadTab = search.tab ?? 'build'
  const setTab = (next: LeadTab) => {
    if (next === 'preview') setFocusKey((key) => key + 1)
    void navigate({
      to: '/agents/build',
      search: (prev: BuilderSearch) => ({
        ...prev,
        tab: next === 'preview' ? ('preview' as const) : undefined,
      }),
      replace: true,
    })
  }
  const standingShown = !!ready?.context.switches.standing_instructions && !builder.isNew
  const firstIngredient = standingShown ? 3 : 2
  const ingredients = useIngredientSections(api, {
    agent: ready?.agent ?? null,
    row: ready?.row ?? null,
    context: ready?.context ?? null,
    isNew: builder.isNew,
    readOnly: !builder.editable,
    firstNumber: firstIngredient,
    onEdit: builder.edit,
  })
  const target: AutonomyTarget | null =
    ready && !builder.isNew && ready.agent.slug && ready.row?.ownership.kind !== 'shared'
      ? { id: ready.agent.id, slug: ready.agent.slug }
      : null
  const ownComputer = useQuery({
    queryKey: ['agent-own-computer', target?.slug ?? ''],
    queryFn: () => computersApi.agentComputer(target?.slug ?? ''),
    enabled: deleting && target !== null && computersAvailable(),
    retry: false,
  })
  const ownComputerName =
    ownComputer.data?.source === 'own' ? (ownComputer.data.computer?.name ?? null) : null
  const autonomy = useAutonomy(
    api,
    target,
    search.tool,
    ready && !builder.isNew ? ready.agent.id : '',
  )
  const [openState, setOpenState] = useState<{ id: string; open: Record<string, boolean> }>({
    id: '',
    open: {},
  })
  const [moreChoice, setMoreChoice] = useState<{ id: string; open: boolean } | null>(null)
  const [committing, setCommitting] = useState(false)
  const [composerWork, setComposerWork] = useState(false)
  const [panelOpen, setPanelOpen] = useState(false)
  const [scrollTo, setScrollTo] = useState<string | null>(null)
  const agentId = ready?.agent.id ?? ''
  const linked = linkedSection(search.section)
  const initialOpen: Record<string, boolean> = {
    approvals: !!search.tool,
    ...(linked ? { [linked]: true } : {}),
  }
  const openSections = openState.id === agentId ? openState.open : initialOpen
  const setOpenSections = (change: (was: Record<string, boolean>) => Record<string, boolean>) =>
    setOpenState((was) => ({
      id: agentId,
      open: change(was.id === agentId ? was.open : initialOpen),
    }))
  const moreOpen =
    settingsMode ||
    (moreChoice?.id === agentId
      ? moreChoice.open
      : (isAdmin && !builder.isNew) ||
        (!!ready && plannedSurfaces(ready.agent.surfaces) > 0) ||
        autonomy.customized ||
        !!search.tool ||
        (!!linked && !isCoreSection(linked)))
  const setMoreOpen = (open: boolean) => setMoreChoice({ id: agentId, open })
  const [seenLink, setSeenLink] = useState(linked)
  if (seenLink !== linked) {
    setSeenLink(linked)
    if (linked) {
      setOpenSections((was) => ({ ...was, [linked]: true }))
      if (!isCoreSection(linked)) setMoreChoice({ id: agentId, open: true })
    }
  }
  moreOpenNow.current = moreOpen
  useEffect(() => {
    if (!scrollTo) return
    document
      .getElementById(sectionId(scrollTo))
      ?.scrollIntoView({ block: 'start', behavior: 'smooth' })
    setScrollTo(null)
  }, [scrollTo])
  const channelsGone = useHiddenSection(['agent-builder', 'channels', agentId], channelsHidden)
  const historyGone = useHiddenSection(
    ['agent-builder', 'instruction-history', agentId],
    historyHidden,
  )
  const ownerId = ready && !builder.isNew && ready.row?.ownership.kind === 'mine' ? agentId : null
  const voiceOn = !!ready?.context.voice.available
  const more = useMoreWork(api, ownerId, voiceOn)
  const voiceBar = useBuilderVoice(api, voiceOn)
  const instructionsGone = useHiddenSection(
    moreKey(agentId, 'instruction-artifact'),
    instructionsHidden,
  )
  const sectionWork = [...autonomy.pending, ...more.pending]
  const autosaveAgent = builder.load.kind === 'ready' ? builder.load.agent : null
  const autosaveWork = builder.dirty || sectionWork.length > 0
  const saveAllRef = useRef<() => Promise<unknown>>(async () => undefined)
  const failedSave = useRef<unknown>(null)
  useEffect(() => {
    if (!settingsMode || builder.isNew || !autosaveWork || builder.saving || committing) return
    if (failedSave.current === autosaveAgent) return
    const timer = window.setTimeout(() => {
      void saveAllRef.current().then((saved) => {
        failedSave.current = saved === null ? autosaveAgent : null
      })
    }, AUTOSAVE_MS)
    return () => window.clearTimeout(timer)
  }, [
    settingsMode,
    builder.isNew,
    autosaveWork,
    builder.saving,
    committing,
    autosaveAgent,
    sectionWork.length,
  ])
  const saveAll = async () => {
    if (builder.isNew) return builder.save()
    const agentChanged = builder.dirty
    if (agentChanged && !(await builder.save({ quiet: true }))) return null
    setCommitting(true)
    try {
      if (agentChanged) await more.policy.reloadTools()
      const failed = [...(await autonomy.commit()), ...(await more.commit())]
      if (failed.length) {
        setOpenSections((was) => ({
          ...was,
          ...Object.fromEntries(failed.map((section) => [section.key, true])),
        }))
        setMoreOpen(true)
        setScrollTo(failed[0]?.key ?? null)
        toast.error(partialSaveToast(failed, agentChanged || sectionWork.length > failed.length))
        return null
      }
      builder.savedToast()
      return true
    } catch {
      toast.error('Could not save. Try again.')
      return null
    } finally {
      setCommitting(false)
    }
  }
  saveAllRef.current = saveAll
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
    const shell: BuilderShellProps = {
      header: { title: 'Agent', back: BACK },
      tabParam: 'tab',
      configLabel: 'Configuration',
      config: null,
      chatLabel: 'Build',
      chat: null,
      failed:
        builder.load.kind === 'failed' ? (
          <LoadFailed
            what="this agent"
            query={{ error: builder.load.error, refetch: builder.load.refetch }}
          />
        ) : undefined,
      ...(builder.load.kind === 'loading'
        ? { config: <StateView state="loading" message="Loading agent…" /> }
        : {}),
    }
    return { shell, about: null }
  }

  const { agent, row, context } = builder.load
  const { isNew, editable } = builder
  const saving = builder.saving || committing
  const dirty = builder.dirty || sectionWork.length > 0
  const pendingWork = dirty || (builder.isNew && composerWork)
  const name = displayName(agent, isNew ? 'New agent' : 'Untitled')
  const owner = isNew || row?.ownership.kind === 'mine'
  const canShare =
    owner &&
    !isNew &&
    !row?.personal_agent &&
    (agent.status === 'ready' || isSharedOrWaiting(row ?? undefined))
  const blocker = builder.readyBlocker

  const markReady = (
    <Button
      variant={isNew ? 'primary' : 'secondary'}
      disabled={saving}
      disabledReason={blocker ?? undefined}
      onClick={builder.toggleStatus}
    >
      Mark ready
    </Button>
  )
  const saveButton = isNew ? (
    <Button variant="secondary" disabled={saving} onClick={() => void saveAll()}>
      {saving ? 'Saving…' : 'Save draft'}
    </Button>
  ) : (
    <Button
      disabled={saving}
      title={dirty ? 'Save your changes to this agent' : undefined}
      disabledReason={
        dirty
          ? undefined
          : 'Nothing to save. Lists like Schedules and Triggers apply each change right away.'
      }
      onClick={() => void saveAll()}
    >
      {saving ? 'Saving…' : 'Save'}
    </Button>
  )
  const draftShared = agent.status === 'draft' && canShare
  const sharedEditor = !isNew && row?.ownership.kind === 'shared'

  const menu: OverflowMenuItem[] = isNew
    ? []
    : [
        ...(owner && !agent.is_default
          ? [{ label: 'Save as template…', onSelect: () => setTemplating(true) }]
          : []),
        ...(context.switches.agent_panel && !agent.is_default
          ? [{ label: 'Agent panel', onSelect: () => setPanelOpen(true) }]
          : []),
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
    subtitle:
      !editable || sharedEditor ? (
        <span title="Shared with you — only the owner can edit or delete it">
          {row?.ownership.owner_name ? `Owned by ${row.ownership.owner_name}` : 'Shared with you'}
        </span>
      ) : dirty && !isNew ? (
        'Unsaved changes'
      ) : undefined,
    ...(editable && !sharedEditor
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
      {panelOpen && (
        <AgentPane api={api} agentId={agent.id} sheet onClose={() => setPanelOpen(false)} />
      )}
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
        savesFirst={builder.dirty}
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
        body={
          ownComputerName
            ? `${builder.deleteBody} Its own computer, ${ownComputerName}, is removed with it.`
            : builder.deleteBody
        }
        confirmLabel="Delete"
        busy={builder.deleting}
        onCancel={() => setDeleting(false)}
        onConfirm={builder.remove}
      />
    </>
  )

  const mineOwner = owner && !isNew
  const firstMore = firstIngredient + 4
  const ownerSpending = !!target && mineOwner && !!context.wallet
  const recipientSpending = !isNew && !!context.wallet && row?.ownership.kind === 'shared'
  const recipientApprovals =
    !isNew && !!context.switches.approval_levels && row?.ownership.kind === 'shared'
  const spendingAgent = {
    id: agent.id,
    slug: agent.slug ?? '',
    owner: mineOwner,
    scoped: autonomy.facts.data?.scoped ?? false,
  }
  const chrome = (key: string, number: number) => ({
    number,
    id: sectionId(key),
    open: !!openSections[key],
    onOpenChange: (open: boolean) => setOpenSections((was) => ({ ...was, [key]: open })),
  })
  const voiceStart =
    firstMore +
    (target ? AUTONOMY_KEYS.length + (ownerSpending ? 1 : 0) : 0) +
    (recipientSpending ? 1 : 0) +
    (recipientApprovals ? 1 : 0)
  const instructionsShown = mineOwner && !instructionsGone
  const voiceShown = mineOwner && voiceOn && !more.voice.hidden
  const policyNumber = voiceStart + (instructionsShown ? 1 : 0) + (voiceShown ? 1 : 0)
  const afterAutonomy = policyNumber + (mineOwner ? 1 : 0)
  const channelsShown = context.switches.chat_channels && !channelsGone
  const boundariesNumber = mineOwner
    ? afterAutonomy +
      (channelsShown ? 1 : 0) +
      (context.switches.instruction_history && !historyGone ? 1 : 0)
    : voiceStart
  const inGroup = (...keys: string[]) => !!linked && keys.includes(linked)
  const historyShown = owner && !isNew && !!context.switches.instruction_history
  const settingsConfig = (
    <SectionLinkContext.Provider value={linked}>
      {voiceBar}
      <SettingsGroup
        title="How it talks"
        note="its tone, greeting and instructions"
        defaultOpen={!linked || inGroup('identity', 'instructions', 'history', 'standing')}
      >
        <IdentitySection
          number={1}
          agent={agent}
          readOnly={!editable}
          onEdit={builder.edit}
          toneOnly
        />
        {instructionsShown && (
          <InstructionsArtifactSection
            key={`instructions-${agent.id}`}
            chrome={chrome('instructions', 2)}
            client={more.client}
            agentId={agent.id}
          />
        )}
        {historyShown && (
          <InstructionHistorySection
            api={api}
            agentId={agent.id}
            slug={agent.slug}
            instructions={agent.instructions}
            dirty={builder.dirty}
            number={3}
            onRestored={builder.adoptInstructions}
          />
        )}
        {standingShown && <StandingSection api={api} agentId={agent.id} owner={owner} number={4} />}
      </SettingsGroup>
      <SettingsGroup
        title="Where it works"
        note="chat, team channels and voice calls"
        defaultOpen={inGroup('surfaces', 'channels', 'voice')}
      >
        {ingredients.moreSections}
        {owner && !isNew && context.switches.chat_channels && (
          <ChannelsSection api={api} agentId={agent.id} number={2} />
        )}
        {voiceShown && (
          <VoiceSection
            chrome={chrome('voice', 3)}
            work={more}
            ready={context.voice.ready}
            agentName={agent.name}
            slug={agent.slug ?? ''}
          />
        )}
      </SettingsGroup>
      <SettingsGroup
        title="What it may do on its own"
        note="without asking you first"
        defaultOpen={inGroup('approvals', 'triggers', 'actionpolicy', 'spending')}
      >
        {target && (
          <AutonomySections
            key={`own-${target.id}`}
            autonomy={autonomy}
            first={1}
            keys={['approvals', 'triggers']}
            open={{
              isOpen: (key) => !!openSections[key],
              setOpen: (key, open) => setOpenSections((was) => ({ ...was, [key]: open })),
            }}
            inboundEnabled={context.switches.inbound_triggers}
            toolsRuntime={context.switches.tools_runtime}
            modelRouting={!!context.switches.model_routing}
          />
        )}
        {mineOwner && (
          <ActionPolicySection
            chrome={chrome('actionpolicy', 3)}
            work={more}
            reportActions={context.switches.report_actions}
          />
        )}
        {(ownerSpending || recipientSpending) && context.wallet && (
          <SpendingSection
            key={`spending-${agent.id}`}
            chrome={chrome('spending', 4)}
            client={more.client}
            agent={spendingAgent}
            wallet={context.wallet}
          />
        )}
        {recipientApprovals && (
          <SharedApprovalsSection
            key={`approvals-${agent.id}`}
            chrome={chrome('approvals', 5)}
            agentId={agent.id}
            client={autonomy.client}
          />
        )}
      </SettingsGroup>
      <SettingsGroup
        title="Limits"
        note="how long and how much a run may take"
        defaultOpen={inGroup('execution', 'boundaries')}
      >
        {target && (
          <AutonomySections
            key={`limits-${target.id}`}
            autonomy={autonomy}
            first={1}
            keys={['execution']}
            open={{
              isOpen: (key) => !!openSections[key],
              setOpen: (key, open) => setOpenSections((was) => ({ ...was, [key]: open })),
            }}
            inboundEnabled={context.switches.inbound_triggers}
            toolsRuntime={context.switches.tools_runtime}
            modelRouting={!!context.switches.model_routing}
          />
        )}
        <BoundariesSection number={2} facts={autonomy.facts.data} limits={context.daily_limit} />
      </SettingsGroup>
      <SettingsGroup
        title="For developers"
        note="its address for scripts and Git access"
        defaultOpen={inGroup('credentials', 'address')}
      >
        <AddressField agent={agent} />
        {target && (
          <AutonomySections
            key={`dev-${target.id}`}
            autonomy={autonomy}
            first={1}
            keys={['credentials']}
            open={{
              isOpen: (key) => !!openSections[key],
              setOpen: (key, open) => setOpenSections((was) => ({ ...was, [key]: open })),
            }}
            inboundEnabled={context.switches.inbound_triggers}
            toolsRuntime={context.switches.tools_runtime}
            modelRouting={!!context.switches.model_routing}
          />
        )}
      </SettingsGroup>
      {dialogs}
    </SectionLinkContext.Provider>
  )
  const shell: BuilderShellProps = {
    header,
    configLabel: 'Configuration',
    configHint: 'what this agent is, editable by hand',
    config: (
      <SectionLinkContext.Provider value={linked}>
        <ConfigPane
          agent={agent}
          isNew={isNew}
          readOnly={!editable}
          banner={voiceBar}
          moreOpen={moreOpen}
          onMoreOpenChange={setMoreOpen}
          onEdit={builder.edit}
          sections={
            <>
              {standingShown && (
                <StandingSection api={api} agentId={agent.id} owner={owner} number={2} />
              )}
              {ingredients.sections}
              <SchedulesSection
                number={firstIngredient + 2}
                agentId={agent.id}
                slug={agent.slug}
                isNew={isNew}
                draft={agent.status === 'draft'}
                plugins={agent.plugins}
                defaultOpen={
                  search.section === 'schedules' || !!search.schedule || !!search.newSchedule
                }
                template={scheduleTemplate.template}
                api={api}
                enabled={!isNew && row?.ownership.kind !== 'shared'}
                personalAgent={owner && !isNew}
                link={{
                  schedule: search.schedule,
                  newSchedule: search.newSchedule,
                  focus: search.focus,
                }}
              />
            </>
          }
          moreSections={
            <>
              {ingredients.moreSections}
              {target && (
                <AutonomySections
                  key={target.id}
                  autonomy={autonomy}
                  first={firstIngredient + 4}
                  open={{
                    isOpen: (key) => !!openSections[key],
                    setOpen: (key, open) => setOpenSections((was) => ({ ...was, [key]: open })),
                  }}
                  inboundEnabled={context.switches.inbound_triggers}
                  toolsRuntime={context.switches.tools_runtime}
                  modelRouting={!!context.switches.model_routing}
                  afterExecution={
                    ownerSpending && context.wallet
                      ? (number) => (
                          <SpendingSection
                            chrome={chrome('spending', number)}
                            client={more.client}
                            agent={spendingAgent}
                            wallet={context.wallet ?? { available: false }}
                          />
                        )
                      : undefined
                  }
                />
              )}
              {recipientSpending && context.wallet && (
                <SpendingSection
                  key={agent.id}
                  chrome={chrome('spending', firstMore)}
                  client={more.client}
                  agent={spendingAgent}
                  wallet={context.wallet}
                />
              )}
              {recipientApprovals && (
                <SharedApprovalsSection
                  key={`approvals-${agent.id}`}
                  chrome={chrome('approvals', firstMore + (recipientSpending ? 1 : 0))}
                  agentId={agent.id}
                  client={autonomy.client}
                />
              )}
              {instructionsShown && (
                <InstructionsArtifactSection
                  key={`instructions-${agent.id}`}
                  chrome={chrome('instructions', voiceStart)}
                  client={more.client}
                  agentId={agent.id}
                />
              )}
              {voiceShown && (
                <VoiceSection
                  chrome={chrome('voice', voiceStart + (instructionsShown ? 1 : 0))}
                  work={more}
                  ready={context.voice.ready}
                  agentName={agent.name}
                  slug={agent.slug ?? ''}
                />
              )}
              {mineOwner && (
                <ActionPolicySection
                  chrome={chrome('actionpolicy', policyNumber)}
                  work={more}
                  reportActions={context.switches.report_actions}
                />
              )}
              {owner && !isNew && context.switches.chat_channels && (
                <ChannelsSection api={api} agentId={agent.id} number={afterAutonomy} />
              )}
              {owner && !isNew && context.switches.instruction_history && (
                <InstructionHistorySection
                  api={api}
                  agentId={agent.id}
                  slug={agent.slug}
                  instructions={agent.instructions}
                  dirty={builder.dirty}
                  number={afterAutonomy + (channelsShown ? 1 : 0)}
                  onRestored={builder.adoptInstructions}
                />
              )}
              <BoundariesSection
                number={boundariesNumber}
                facts={autonomy.facts.data}
                limits={context.daily_limit}
              />
            </>
          }
        >
          {dialogs}
        </ConfigPane>
      </SectionLinkContext.Provider>
    ),
    dirty: pendingWork,
    leave: leaveCopy(isNew, agent.name.trim()),
    chatLabel: 'Conversation',
    chatDrop: {
      onFiles: (files) => dropFiles.current?.(files),
      disabled: !editable || tab !== 'build',
    },
    chat: (
      <LeadTabs
        tab={tab}
        onTab={setTab}
        build={
          <BuildPane
            api={api}
            agent={agent}
            isNew={isNew}
            readOnly={!editable}
            context={builder.load.context}
            templateId={search.template}
            save={builder.save}
            apply={builder.apply}
            onComposerWork={setComposerWork}
            dropFiles={dropFiles}
          />
        }
        preview={
          <PreviewPane
            controller={preview.controller}
            brand={name}
            emptyText={`Talk to ${name} the way your team will.`}
            placeholder={`Ask ${name}…`}
            greeting={preview.greeting}
            note={recipient ? RECIPIENT_NOTE : previewNote(isNew)}
            stale={preview.stale}
            locked={agent.name.trim() ? null : 'Start by defining your agent.'}
            focusKey={focusKey}
          />
        }
      />
    ),
  }
  if (!settingsMode) return { shell, about }
  const settingsHeader: BuilderShellProps['header'] = {
    title: name,
    subtitle: editable ? 'Advanced settings · changes save as you make them' : 'Advanced settings',
    back: {
      href: `/agents?open=${encodeURIComponent(agent.id)}`,
      label: `Back to ${name}’s chat`,
    },
    mark: <AgentAvatar seed={agent.id} size={32} kind="named" />,
    status: headerStatus(row, agent),
    ...(editable && !sharedEditor
      ? {
          secondaryAction: canShare ? (
            <ShareButton row={row} onClick={() => setSharing(true)} />
          ) : undefined,
          primaryAction: agent.status === 'draft' ? markReady : undefined,
          menu,
          menuLabel: `More actions for ${name}`,
        }
      : {}),
  }
  return {
    shell: {
      header: settingsHeader,
      config: settingsConfig,
      configLabel: 'Advanced settings',
      dirty: shell.dirty,
      leave: shell.leave,
      tabParam: shell.tabParam,
      settingsOnly: true,
    },
    about,
  }
}
