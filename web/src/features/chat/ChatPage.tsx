import { DecisionView, type DecisionHandlers } from './DecisionView'
import { OutsideContentBanner } from './OutsideContentBanner'
import { markViewContextSent, pendingViewContext, referToRow } from './genui/viewState'
import { chosenFilesContext } from './foundDocuments'
import { splitViewContext, withViewContext } from './genui/viewContext'
import { ChatDock, chatColumn, SidePanel, useNarrow } from '../../patterns'
import { Button, ChatNotice, useFileDropTarget } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import type { ApiClient } from '../../api/client'
import { nearbyOn } from '../nearby/nearby'
import { StateView } from '../../patterns'
import { PageTitledContext } from '../../patterns/PaneHost'
import { RecordTitle } from '../../patterns/RecordTitle'
import type { OverflowMenuItem } from '../../patterns/OverflowMenu'
import { withAskContext, type AskContext } from '../../patterns/askContext'
import { LeaveGuard } from '../../patterns/leaveGuard'
import { ConfirmAction } from '../../patterns/ConfirmAction'
import { toast } from '../../patterns/toast'
import { ActionNote } from './ActionNote'
import { AgentPicker } from './AgentPicker'
import { ChatLanding } from './ChatLanding'
import {
  isAgentPaused,
  isArtifactBound,
  pausedLine,
  sharedAgentLine,
  unavailableToolsText,
} from './agentIdentity'
import type { SendFeedback } from './AnswerFooter'
import { adminReport, fixRequest, reportedQuestion, type SendBadAnswer } from './badAnswer'
import { AgentPane } from './AgentPane'
import { AgentPanelButton } from './AgentPanelButton'
import {
  ComputerPane,
  ComputerPaneButton,
  STARTING_COMPUTER_LABEL,
  usesTheBrowser,
} from './ComputerPane'
import {
  COMPUTERS_KEY,
  computersAvailable,
  useAgentComputer,
  useComputersSettled,
} from '../computers/api'
import { onDockOpen } from '../computers/dock'
import { resolvePanelAgent } from './panelAgent'
import { AppPreviewPane, type AppPaneHandle } from './AppPreviewPane'
import { ArtifactDock } from './ArtifactDock'
import { CitationPanel } from './CitationPanel'
import { DocumentPreviewPanel } from './DocumentPreviewPanel'
import { DeckPane } from './DeckPane'
import { EarlierConversationBar } from './EarlierConversationBar'
import { FilePreviewDialog } from './FilePreviewDialog'
import { FilesButton } from './FilesButton'
import {
  asPreviewTarget,
  isDeck,
  previewTargetOf,
  type FileRef,
  type PreviewTarget,
} from './sessionFiles'
import { END, placeRuns, replyHeadline } from './runCards'
import { RunCard } from '../agent-conversation/RunCard'
import { useAgentConversation } from './useAgentConversation'
import { useAppPreview } from './useAppPreview'
import {
  CLEARING_LABEL,
  talkedSinceClear,
  useDesignerAsks,
  useReportStartOver,
  useStartOverSend,
  useWorkflowBridge,
  withoutPendingClear,
  withPrefill,
} from './useWorkflowBridge'
import { CLEAR_COMMAND, type StartOverState } from './workflowPropose'
import { cannotContinue } from './useWorkflowSession'
import { CallButton } from './CallButton'
import { useCollabMenu } from './collab/useCollabMenu'
import { useVoiceCall } from './useVoiceCall'
import { useVoiceFrames } from './useVoiceFrames'
import { useVoiceRefresh } from './useVoiceRefresh'
import { VoiceCallBar } from './VoiceCallBar'
import { callTarget } from './voiceAgent'
import { agentPageMenu, openAgentRunDetails } from './agentPage'
import { useTopicFirstShowRun } from './useTopicFirstShowRun'
import {
  afterNextPaint,
  shownSession,
  useArtifactsReport,
  useHistoryPaintedReport,
  useSessionReport,
} from './paneReports'
import { useRunCards } from './useRunCards'
import { useCitationPane } from './useCitationPane'
import { useDocumentPane } from './useDocumentPane'
import { useDeckPane } from './useDeckPane'
import { useLibrarySaves } from './useLibrarySaves'
import { useSessionFiles } from './useSessionFiles'
import { FILE_PREVIEW } from '../../deck-preview/events'
import { useLookNext } from '../../patterns/look'
import { ArtifactsStrip } from './ArtifactsStrip'
import { ChatLayout } from './ChatLayout'
import { ChatStage } from './ChatStage'
import { homeDashboardApi } from '../dashboard/api'
import { DiscussSubject } from './DiscussSubject'
import type { PinToHome } from './pinHome'
import { LegacyCompanionNote } from './LegacyCompanionNote'
import { StarterQuestions } from './StarterQuestions'
import { artifactsApi } from './artifactsApi'
import { scheduleProposalsApi } from '../schedule-proposals/api'
import { settingsChangesApi } from '../settings-changes/api'
import { conversationalAgentsApi } from '../conversational-agents/api'
import { chatConnectionsApi, connectionCardKey, type ConnectionCard } from '../chat-connections/api'
import { useConnectionCardsLive } from '../chat-connections/ConnectionOfferCard'
import { connectionCardOf } from '../chat-connections/connectionCardResult'
import { packageAccessApi } from '../package-access/api'
import { workflowRunCardApi } from '../workflow-run-card/api'
import { canAddConnection } from '../chat-connections/access'
import { ConnectionPickerDialog } from '../chat-connections/ConnectionPickerDialog'
import { usePickedConnections } from '../chat-connections/useConnectionEntry'
import { returnedSignIn, signInMessage, takeSignIn } from '../chat-connections/signInReturn'
import { addDecision, type CardDecision, decisionMessage } from '../settings-changes/cardDecisions'
import {
  dataAppTitle,
  httpHref,
  refusalCopy,
  subjectHref,
  subjectTitle,
  targetFrom,
} from './artifactTarget'
import { intentOf, type DiscussSearch } from './discussLink'
import { chatErrorCopy, conversationUnreachableCopy, openEngineSetup } from './errorCopy'
import { acceptBody, type ComposerSeed } from './nextActions'
import { findMainConversation, useAgentLink } from './useAgentLink'
import { useAgentPick, type AgentPick } from './useAgentPick'
import { peekHomeAsk } from '../../patterns/askHandoff'
import { userBlocks } from './userBlocks'
import { failedTurnNotice } from './failedTurn'
import { handoffQuestion, seededDraft, useBootHandoffs } from './useBootHandoffs'
import {
  chatApi,
  errorStatus,
  unavailableToolCount,
  type PickerAgent,
  type SessionFile,
  type SessionRow,
} from './api'
import { PublishFileDialog } from './PublishFileDialog'
import { addSubject, runAddCommand } from './addCommand'
import { Composer } from './Composer'
import { queueDesignerPrompt, type DesignerQueue } from './designerQueue'
import { EMPTY_TAKEN, isEmptyTaken, type TakenAttachments } from './attachments'
import type { MediaUpload } from './mediaAccept'
import { createJourneys } from './journeys'
import type { UploadAction } from './PlusMenu'
import { RenameTopicDialog } from './RenameTopicDialog'
import { ConversationFilesPanel, FilesPanelButton } from './ConversationFiles'
import { emptyTranscript, type ConversationArtifact, type TranscriptItem } from './model'
import { SessionFilesPanel } from './SessionFilesPanel'
import { StarterList } from './StarterList'
import { AgentFirstPrompts } from './AgentFirstPrompts'
import { RecentChats } from './RecentChats'
import { starterAction, type Starter } from './starters'
import { designerStarters } from './designerStarters'
import { DesignerLanding } from './DesignerLanding'
import { bypassesOnboarding, landingMode, threadHeaderTitle } from './landingMode'
import { BackToAgents, ThreadHeader, type ThreadAgent } from './ThreadHeader'
import { ToolsNote } from './ToolsNote'
import { AGENT_CONVERSATIONS_UPDATED, reloadRail, sameOriginParent } from './railBridge'
import { topicErrorMessage } from './topicError'
import {
  continueTopicError,
  deleteTopicError,
  topicMenuHead,
  topicMenuTail,
  topicTitle,
} from './topicMenu'
import { conversationApi } from '../agent-conversation/api'
import { startTopic } from '../agent-conversation/startTopic'
import { copyTranscript } from './transcriptExport'
import { answerStarted, askNotSentYet, lastUserText, transcriptReducer } from './transcriptReducer'
import { Transcript } from './Transcript'
import { useChatSession } from './useChatSession'
import { useComposerAttachments, type ComposerAttachments } from './useComposerAttachments'
import { useComposerContext } from './useComposerContext'
import { useBubbleReactions } from './useBubbleReactions'
import {
  BubbleActionsProvider,
  clipExcerpt,
  COPY_ONLY_BUBBLES,
  type BubbleTarget,
} from './bubbleActions'
import { seedComposerDraft, useComposerDraft } from './useComposerDraft'
import { useArtifactDock } from './useArtifactDock'
import { useDiscussPrefill } from './useDiscussPrefill'
import { useDiscussStart } from './useDiscussStart'
import { useDiscussSubject } from './useDiscussSubject'
import { useSidePane } from './useSidePane'
import { stackApi } from './stackApi'
import { useMemoryChoice, type MemoryChoice } from './useMemoryChoice'
import { useModelChoice, type ModelChoice } from './useModelChoice'
import { ModelPicker } from './ModelPicker'
import { ApprovalLevelPicker } from './ApprovalLevelPicker'
import { StopAskingContext, useChatApprovalLevel } from './useChatApprovalLevel'
import { lastAnswerAt } from './modelChoice'
import { useSlashCommands } from './useSlashCommands'
import { uploadsApi } from './uploadsApi'
import { useComposerShortcuts } from './useComposerShortcuts'
import { useIdlePrefetch } from './useIdlePrefetch'
import { useLanding } from './useLanding'
import { useRailSync } from './useRailSync'
import { useNotifyNudge } from './useNotifyNudge'
import { greetingFor } from './welcomeGreeting'
import { useWelcomeTour } from './useWelcomeTour'
import { NotifyOfferCard } from './NotifyOfferCard'
import { QuestionOfferCard } from './QuestionOfferCard'
import { useQuestionOffer } from './useQuestionOffer'
import { DecisionOfferCard } from './DecisionOfferCard'
import { decisionOfferApi } from './decisionOfferApi'
import { isDecisionOfferHidden, rememberDecisionOfferHidden } from './decisionOfferHidden'
import { decisionOfferKey, useDecisionOffer } from './useDecisionOffer'
import { GapResolverCard } from './GapResolverCard'
import { GAP_INTRO, gapCandidates, gapDone } from './gapResolver'
import type { StackCandidate } from './addCommand'
import { dismissTourIfShowing } from './shellBridge'
import { useReleaseEmpty } from './useReleaseEmpty'
import { landingApi } from './landingApi'
import { useViewportRest } from './useViewportRest'
import { AutoNoted } from './AutoNoted'
import { flushDeletes } from './userNotes'
import { statusLine, waitingOnHandoff, withLiveWork } from '../agent-conversation/model'
import { useAgentConversationHost, useHostRequest } from '../agent-conversation/host'
import { useHistoryStep } from '../agent-conversation/useAgentPanel'
import { AgentProblemsNote } from '../agent-conversation/AgentProblemsNote'
import { fetchAgentDetail } from '../agents-list/agentQueries'
import { isRecipient, rowStatus } from '../agents-list/model'
import type { ScheduleRow } from '../agent-schedules/types'
import { StatusMark } from '../../patterns'
import { ConversationHistory } from './ConversationHistory'
import { guardOn, type Bootstrap } from '../../bootstrap'
import { waitingOn } from './waitingOn'
import { ChatLoading } from './ChatLoading'
import {
  computerHintFor,
  rememberComputerHint,
  rememberTailHint,
  tailHintFor,
} from '../agents-list/revealHints'

type UserMemory = NonNullable<Bootstrap['user_memory']>

export interface ChatPageProps {
  api: ApiClient
  chatId: string | null
  brand: string
  landingPreview: string | null
  viewer: { name: string | undefined; email: string | undefined }
  embeddedAgent: string | null
  agentProfiles: boolean
  agentConversations: boolean
  conversationPrewarm?: boolean
  backgroundRuns?: boolean
  adminChanges?: boolean
  link: DiscussSearch
  workflow?: string
  proposeEdits?: boolean
  sessionTitle?: string
  onCannotContinue?: () => void
  readerOrigin: string
  publicLinks: boolean
  journeyMetrics: boolean
  admin: boolean
  userMemory: UserMemory | undefined
  mediaUpload: MediaUpload | undefined
  messageMaxChars?: number
  pinToHome: boolean
  sendWhileAnswering?: boolean
  voice: Bootstrap['voice']
  agentPanel: boolean
  agentChatSetup?: boolean
  agentTopics?: boolean
  questionOffers?: boolean
  decisionOffers?: boolean
  onCreated: (chatId: string) => void
  onOpen: (chatId: string, pinned?: boolean) => void
  onClearLink: () => void
  onClearQuestion: () => void
  onClearAgent: () => void
  onNewChat: () => void
}

const LOOKUP_RETRY_FIRST_MS = 1_000
const LOOKUP_RETRY_MAX_MS = 10_000

const liveConversation = async (
  client: Pick<ReturnType<typeof chatApi>, 'agentConversations'>,
  agentRef: string,
  profilePending: boolean,
  profile: PickerAgent | undefined,
): Promise<{ session_id: string } | null> => {
  if (profilePending || profile?.is_default === true) return null
  const listed = await client.agentConversations(agentRef)
  return listed.live_session_id ? { session_id: listed.live_session_id } : null
}

export const usePaneMainConversation = ({
  client,
  chatId,
  agentRef,
  conversations,
  profiles,
  profilePending,
  profile,
  onOpen,
  onUnreachable,
}: {
  client: Pick<
    ReturnType<typeof chatApi>,
    'rail' | 'agents' | 'ensureMainConversation' | 'agentConversations'
  >
  chatId: string | null
  agentRef: string | null
  conversations: boolean
  profiles: boolean
  profilePending: boolean
  profile: PickerAgent | undefined
  onOpen: (id: string) => void
  onUnreachable?: (unreachable: boolean) => void
}) => {
  const [looked, setLooked] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)
  const queryClient = useQueryClient()
  const looking =
    agentRef !== null && (conversations || profiles) && chatId === null && looked !== agentRef
  const open = useRef(onOpen)
  const unreachable = useRef(onUnreachable)
  useEffect(() => {
    open.current = onOpen
    unreachable.current = onUnreachable
  })
  useEffect(() => {
    if (!looking || agentRef === null) return
    let cancelled = false
    const railFromCache = () =>
      queryClient.query({
        queryKey: ['chat', 'rail'],
        queryFn: () => client.rail(),
        staleTime: 60_000,
      })
    const found = conversations
      ? findMainConversation({ ...client, rail: railFromCache }, agentRef).then((sessionId) => {
          if (sessionId) return { session_id: sessionId }
          if (
            cancelled ||
            profilePending ||
            profile?.is_default !== false ||
            isAgentPaused(profile) ||
            profile.status === 'paused'
          )
            return null
          return client.ensureMainConversation(agentRef)
        })
      : liveConversation(client, agentRef, profilePending, profile)
    let retry: ReturnType<typeof setTimeout> | null = null
    found.then(
      (main) => {
        if (cancelled) return
        unreachable.current?.(false)
        if (main || !profilePending) setLooked(agentRef)
        if (main) open.current(main.session_id)
      },
      (error: unknown) => {
        if (cancelled) return
        const status = errorStatus(error)
        if (status === 0 || status >= 500) {
          unreachable.current?.(true)
          retry = setTimeout(
            () => setAttempt((n) => n + 1),
            Math.min(LOOKUP_RETRY_MAX_MS, LOOKUP_RETRY_FIRST_MS * 2 ** Math.min(attempt, 4)),
          )
        } else setLooked(agentRef)
      },
    )
    return () => {
      cancelled = true
      if (retry !== null) clearTimeout(retry)
    }
  }, [looking, conversations, agentRef, client, profilePending, profile, queryClient, attempt])
  return looking
}

const DESIGNER_QUEUED = 'Sends when the designer finishes'
const NO_ARTIFACTS: readonly ConversationArtifact[] = []
const NO_SCHEDULES: readonly ScheduleRow[] = []
const NO_RUNS: ReadonlySet<string> = new Set()
const sinceCleared = (items: readonly TranscriptItem[]): readonly TranscriptItem[] => {
  for (let at = items.length - 1; at >= 0; at -= 1) {
    if (items[at]?.kind === 'cleared') return items.slice(at + 1)
  }
  return items
}
const MENU_WAITS = 'Available once the conversation has loaded'

export const ChatPage = ({
  api,
  chatId,
  brand,
  landingPreview,
  viewer,
  embeddedAgent,
  agentProfiles,
  agentTopics = false,
  agentConversations,
  conversationPrewarm = false,
  backgroundRuns = false,
  adminChanges = false,
  link,
  workflow,
  proposeEdits = false,
  sessionTitle,
  onCannotContinue,
  readerOrigin,
  publicLinks,
  journeyMetrics,
  admin,
  userMemory,
  mediaUpload,
  messageMaxChars,
  pinToHome,
  sendWhileAnswering = false,
  voice,
  agentPanel,
  agentChatSetup = false,
  questionOffers = false,
  decisionOffers = false,
  onCreated,
  onOpen,
  onClearLink,
  onClearQuestion,
  onClearAgent,
  onNewChat,
}: ChatPageProps) => {
  const nearbyEnabled = useMemo(() => nearbyOn(), [])
  const client = useMemo(() => chatApi(api), [api])
  const decisionClient = useMemo(() => decisionOfferApi(api), [api])
  const queryClient = useQueryClient()
  const host = useAgentConversationHost()
  const active = host?.active ?? true
  const [journeys] = useState(() => createJourneys(client.journeys, journeyMetrics))
  const draft = useComposerDraft(viewer.email ?? '', chatId)
  const [handoff, setHandoff] = useState(() =>
    link.q ? null : handoffQuestion(peekHomeAsk(), chatId, draft.value),
  )
  const viewport = useViewportRest(proposeEdits ? 0 : undefined)
  const textareaRef = useRef<HTMLTextAreaElement | null>(null)
  const attachmentsRef = useRef<ComposerAttachments | null>(null)
  const memoryRef = useRef<MemoryChoice | null>(null)
  const modelRef = useRef<ModelChoice | null>(null)
  const agentPickRef = useRef<AgentPick | null>(null)
  const composerContext = useComposerContext()
  const agentPick = useAgentPick(chatId)
  const seedRef = useRef<ComposerSeed | null>(null)
  const contextRestore = useRef(composerContext.restore)
  const contextDiscard = useRef(composerContext.discard)
  const lockedRef = useRef(false)
  const [renaming, setRenaming] = useState(false)
  const [deletingTopic, setDeletingTopic] = useState(false)
  const [tool, setTool] = useState<UploadAction | null>(null)
  const sidePane = useSidePane()
  const { open: openSidePane, close: closeSidePane } = sidePane
  const browserOpener = useRef<(tool: string) => void>(() => {})
  const computerPaneDismissed = useRef<string | null>(null)
  const [preview, setPreview] = useState<PreviewTarget | null>(null)
  const deckPane = useDeckPane(chatId, sidePane)
  const citationPane = useCitationPane(client, chatId, sidePane)
  const documentPane = useDocumentPane(sidePane, chatId)
  const appPreview = useAppPreview(client, chatId, sidePane)
  const appPaneRef = useRef<AppPaneHandle | null>(null)
  const [appPaneDirty, setAppPaneDirty] = useState(false)
  const unsavedEdits = appPaneDirty && sidePane.isOpen('app')
  const reportUnsaved = host?.onUnsavedChange
  useEffect(() => {
    if (!reportUnsaved) return
    reportUnsaved(unsavedEdits)
    return () => reportUnsaved(false)
  }, [unsavedEdits, reportUnsaved])
  const [codeAsk, setCodeAsk] = useState<AskContext | null>(null)
  const workflowBridge = useWorkflowBridge(workflow, proposeEdits)
  const saves = useLibrarySaves(client, chatId)
  const touched = useRef(0)
  const artifactsClient = useMemo(() => artifactsApi(api), [api])
  const scheduleProposalsClient = useMemo(() => scheduleProposalsApi(api), [api])
  const conversationalAgentsClient = useMemo(() => conversationalAgentsApi(api), [api])
  const chatConnectionsClient = useMemo(() => chatConnectionsApi(api), [api])
  const workflowRunCardClient = useMemo(() => workflowRunCardApi(api), [api])
  const packageAccessClient = useMemo(() => packageAccessApi(api), [api])
  const opened = useRef<string | null>(chatId)
  const createdHere = useRef<string | null>(null)
  const startedHere = useRef<string | null>(null)

  const sessions = useQuery({
    queryKey: ['chat', 'sessions'],
    queryFn: () => client.sessions(),
  })
  const agents = useQuery({
    queryKey: ['chat', 'agents', 'picker'],
    queryFn: () => client.agents(),
    enabled: agentProfiles,
    staleTime: 60_000,
  })
  const agentsPending = agentProfiles && agents.isPending
  const embeddedProfile = embeddedAgent
    ? agents.data?.find((a) => a.id === embeddedAgent || a.slug === embeddedAgent)
    : undefined
  const row = sessions.data?.find((s) => s.id === chatId)
  const rowThread = row?.agent_thread
  const lookupThread =
    agentConversations &&
    (row ? rowThread === 'main' || rowThread === 'topic' : chatId !== null && !sessions.isPending)
  const [topicsOn] = useState(() => guardOn('agent_topics'))
  const rail = useQuery({
    queryKey: ['chat', 'rail'],
    queryFn: () => client.rail(),
    enabled: chatId !== null && lookupThread,
    staleTime: 60_000,
    retry: false,
    meta: { errorShownInline: true },
  })
  const railRow = rail.data?.find((r) => r.session_id === chatId)
  const topic = useQuery({
    queryKey: ['chat', 'topic', chatId],
    queryFn: () => client.topic(chatId ?? ''),
    enabled: chatId !== null && lookupThread && topicsOn && !rail.isPending && !railRow,
    retry: false,
    meta: { errorShownInline: true },
  })
  const threadKind = row ? rowThread : railRow ? 'main' : topic.data?.kind
  const isTopic = threadKind === 'topic'
  const threadKnown =
    row !== undefined ||
    railRow !== undefined ||
    (!sessions.isPending &&
      (!lookupThread ||
        (!rail.isPending && (railRow !== undefined || !topicsOn || !topic.isPending))))
  const newestFirst = threadKind === 'main' || threadKind === 'topic'
  const patchTopic = useMutation({
    mutationFn: (body: { title?: string; closed?: boolean }) =>
      client.patchTopic(chatId ?? '', body),
    onSuccess: (view) => {
      queryClient.setQueryData(['chat', 'topic', chatId], view)
      void queryClient.invalidateQueries({ queryKey: ['chat', 'sessions'] })
    },
    meta: { success: { inPlace: true }, errorShownInline: true },
  })

  useLayoutEffect(() => {
    if (chatId && chatId !== opened.current && chatId !== createdHere.current) {
      journeys.start('chat_open')
    }
    opened.current = chatId
  }, [chatId, journeys])

  useEffect(() => () => flushDeletes(false), [chatId])

  useEffect(() => {
    const onHide = () => flushDeletes(true)
    window.addEventListener('pagehide', onHide)
    return () => window.removeEventListener('pagehide', onHide)
  }, [])

  useEffect(() => {
    journeys.start('chat_load', 0)
    const onHide = () => {
      if (document.hidden) journeys.abandon()
    }
    document.addEventListener('visibilitychange', onHide)
    window.addEventListener('pagehide', journeys.abandon)
    return () => {
      document.removeEventListener('visibilitychange', onHide)
      window.removeEventListener('pagehide', journeys.abandon)
    }
  }, [journeys])

  const prepareConversation = conversationPrewarm && !workflow && !landingPreview && !link.artifact
  const session = useChatSession({
    api,
    chatId,
    brand,
    viewerEmail: viewer.email,
    newestFirst: threadKnown ? newestFirst : null,
    embeddedAgent,
    agentConversations,
    conversationPrewarm: prepareConversation,
    backgroundRuns,
    adminChanges,
    pageSurface: true,
    journeys,
    onCreated: (id) => {
      createdHere.current = id
      startedHere.current = id
      draft.claim(id)
      onCreated(id)
    },
    onLeave: onNewChat,
    onRestoreDraft: (text) => {
      setHandoff(null)
      draft.restore(text)
    },
    onResubmitted: (text, taken, context) => {
      if (draft.value.trim() === text.trim()) draft.setValue('')
      attachmentsRef.current?.discard(taken)
      contextDiscard.current(context)
    },
    draftText: () => draft.value,
    composerAttachments: () => attachmentsRef.current?.snapshot() ?? EMPTY_TAKEN,
    onRestoreAttachments: (taken) => attachmentsRef.current?.restore(taken),
    memoryOff: () => memoryRef.current?.wantsOff() ?? false,
    pickedAgent: () => agentPickRef.current?.key ?? embeddedAgent,
    onAgentRefused: () => agentPickRef.current?.refuse(),
    adoptModel: (id) => modelRef.current?.adopt(id),
    applyModel: (id) => modelRef.current?.apply(id) ?? Promise.resolve(),
    onRestoreContext: (taken) => contextRestore.current(taken),
    onFrame: (frame) => {
      appPreview.onFrame(frame)
      workflowBridge.onFrame(frame)
      if (frame.type === 'tool_call') browserOpener.current(frame.tool)
      if (
        backgroundRuns &&
        frame.type === 'tool_result' &&
        !frame.is_error &&
        (frame.tool === 'BackgroundRun' || frame.tool === 'BackgroundRunUpdate')
      ) {
        const id = session.currentChatId()
        void queryClient.invalidateQueries({
          queryKey: ['chat', 'agent-runs'],
          predicate: (query) => query.queryKey[3] === id,
        })
      }
    },
    workingCopy: workflowBridge.workingCopy,
  })

  const preparing = session.preparationPending || session.line?.origin === 'startup'
  const visibleLine =
    prepareConversation && session.line?.origin === 'startup' ? null : session.line
  const invalidatePreparation = session.invalidatePreparation
  const chooseAgent = agentPick.pick
  const pickAgent = useCallback(
    (id: string | null, key: string | null) => {
      invalidatePreparation()
      chooseAgent(id, key)
    },
    [invalidatePreparation, chooseAgent],
  )

  const attachments = useComposerAttachments({
    api,
    brand,
    chatId,
    recovered: draft.recovered,
    ensureChat: session.ensureChat,
    currentChatId: session.currentChatId,
  })

  useEffect(() => {
    attachmentsRef.current = attachments
    agentPickRef.current = agentPick
    contextDiscard.current = composerContext.discard
  })

  const canArtifacts = useQuery({
    queryKey: ['chat', 'artifacts-enabled'],
    queryFn: () => uploadsApi(api).probeArtifacts(),
    staleTime: Infinity,
    retry: false,
    meta: { errorShownInline: true },
  })

  const drop = useFileDropTarget({
    noClick: true,
    noKeyboard: true,
    onFilesChange: (files) => {
      if (!lockedRef.current) attachments.addFiles(files)
    },
  })

  useEffect(() => {
    if (!session.loading) journeys.end('chat_load')
  }, [session.loading, journeys])

  const pickerAgent = agents.data?.find(
    (a) => a.id === (row?.agent_id ?? railRow?.agent_id ?? topic.data?.agent_id),
  )
  const paused = isAgentPaused(pickerAgent)
  const sharedLine = sharedAgentLine(pickerAgent)
  const sharedTools = useQuery({
    queryKey: ['chat', 'agent-unavailable-tools', pickerAgent?.id ?? ''],
    queryFn: async () =>
      unavailableToolCount(await fetchAgentDetail(queryClient, api, pickerAgent?.id ?? '')),
    enabled: sharedLine !== null && Boolean(pickerAgent?.id),
    staleTime: 60_000,
    retry: false,
    meta: { errorShownInline: true },
  })
  const panelInParent = embeddedAgent !== null && (host !== null || window.parent !== window)
  const pageAgent = embeddedAgent !== null ? (host?.agent ?? null) : null
  const pageSchedules = host?.schedules ?? NO_SCHEDULES
  const pageSummary = host?.scheduleHint ?? pageSchedules
  const topicsVersion = host?.topicsVersion ?? 0
  const seenTopicsVersion = useRef(topicsVersion)
  useEffect(() => {
    if (seenTopicsVersion.current === topicsVersion) return
    seenTopicsVersion.current = topicsVersion
    if (chatId !== null)
      void queryClient.invalidateQueries({ queryKey: ['chat', 'topic', chatId], exact: true })
  }, [chatId, topicsVersion, queryClient])
  const embeddedIdentity = embeddedProfile ?? pageAgent ?? undefined
  const isDefault =
    row?.agent_is_default ??
    railRow?.is_default ??
    (embeddedIdentity ? embeddedIdentity.is_default === true : true)
  const agent: ThreadAgent = {
    seed: row?.agent_id ?? railRow?.agent_id ?? embeddedIdentity?.id ?? brand,
    label: isDefault
      ? brand
      : (pageAgent?.name ??
        row?.agent_name ??
        row?.agent_label ??
        railRow?.agent_name ??
        embeddedIdentity?.name ??
        brand),
    isDefault,
  }
  const titlePending = session.loading || (chatId !== null && sessions.isPending)
  const identityPending = chatId !== null && !row && !railRow && sessions.isPending
  const askedFirst = lastUserText(session.state)
  const askedTitle = handoff ?? (askedFirst.length === 1 ? askedFirst[0] : undefined)
  const knownTitle = isTopic
    ? (session.state.title ?? topic.data?.title ?? row?.title ?? undefined)
    : (session.state.title ??
      topic.data?.title ??
      row?.title ??
      sessionTitle ??
      (askedTitle ? userBlocks(askedTitle).question.split('\n')[0]?.slice(0, 80) : undefined))
  const untitledTopic = isTopic && !knownTitle && topic.data !== undefined
  const title = untitledTopic ? topicTitle(null) : (knownTitle ?? 'Untitled chat')
  const headerTitle = untitledTopic ? title : (knownTitle ?? (titlePending ? '' : title))
  const topicClosed = isTopic && !!topic.data?.closed_at
  const history = useMemo(() => lastUserText(session.state), [session.state])
  const hasTurns = session.state.items.some((item) => item.kind === 'message')
  const memory = useMemoryChoice({
    on: userMemory?.on === true,
    chatId,
    row,
    hasTurns,
    agentPicked: embeddedAgent !== null || agentPick.key !== null,
  })
  const slash = useSlashCommands(client, draft.value)
  const stack = useMemo(() => stackApi(api), [api])

  useEffect(() => {
    memoryRef.current = memory
  })
  const freshMemoryOff = memory.wantsOff()
  const prewarm = session.prewarm
  useEffect(() => {
    if (prepareConversation && active) prewarm()
  }, [prepareConversation, active, agentPick.key, freshMemoryOff, prewarm])
  const agentId =
    row?.agent_id ??
    railRow?.agent_id ??
    topic.data?.agent_id ??
    (backgroundRuns ? session.toolsNote?.agent_id : undefined) ??
    undefined
  const agentRef = agentId ?? null
  const panelAgent = resolvePanelAgent({
    threadAgentId: agentId,
    embeddedAgentId: embeddedIdentity?.id,
    isDefault,
    agentDeleted: row?.agent_deleted === true,
    artifactBound: isArtifactBound(row),
  })
  const conversationAgent = panelAgent && !isTopic && threadKnown ? agentRef : null
  const runsAgent = !agentProfiles ? null : backgroundRuns && chatId ? agentRef : conversationAgent
  const [detailRunId, setDetailRunId] = useState<string | null>(null)
  const runDetail = useQuery({
    queryKey: ['chat', 'run-card', runsAgent, detailRunId],
    queryFn: () => client.runCard(runsAgent ?? '', detailRunId ?? ''),
    enabled: backgroundRuns && !!runsAgent && !!detailRunId && sidePane.isOpen('run'),
    retry: false,
    meta: { errorShownInline: true },
    refetchInterval: (query) => (query.state.data?.live ? 5000 : false),
  })
  useEffect(() => {
    setDetailRunId(null)
    closeSidePane('run')
  }, [chatId, closeSidePane])
  useEffect(() => {
    if (!backgroundRuns || !active || !sidePane.isOpen('run')) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return
      const overlay = Array.from(
        document.querySelectorAll('[role="dialog"], [role="alertdialog"], [role="menu"]'),
      ).some((node) => node.getClientRects().length > 0)
      if (!overlay) closeSidePane('run')
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [backgroundRuns, active, sidePane, closeSidePane])
  const chatComputer = useAgentComputer(agentId ?? '')
  const computerListSettled = useComputersSettled()
  const computerAgent = agentId ?? embeddedIdentity?.id
  const computerHint = computerAgent ? computerHintFor(computerAgent) : undefined
  const computersSettled = computerListSettled || computerHint !== undefined
  const knownComputer = computerListSettled ? chatComputer?.id : (computerHint ?? undefined)
  useEffect(() => {
    if (computerListSettled && computersAvailable() && agentId)
      rememberComputerHint(agentId, chatComputer?.id ?? null)
  }, [computerListSettled, agentId, chatComputer?.id])
  const conversationComputerId =
    computersAvailable() && (chatId || host !== null) ? knownComputer : undefined
  const paneComputerId = !panelInParent || host !== null ? (conversationComputerId ?? null) : null
  const startingComputer = session.state.turnInFlight && session.state.computerStarting === true
  const phone = useNarrow()
  const waitingKey = Object.values(session.state.decisions)
    .filter((card) => card.decision === null)
    .map((card) => card.requestId)
    .join(' ')
  const [computerOverWaiting, setComputerOverWaiting] = useState<string | null>(null)
  const computerYields = phone && waitingKey !== '' && computerOverWaiting !== waitingKey
  const computerPaneOpen =
    active && sidePane.isOpen('computer') && paneComputerId !== null && !computerYields
  const openComputerPane = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: COMPUTERS_KEY, exact: true })
    openSidePane('computer')
  }, [queryClient, openSidePane])
  const reopenComputerPane = () => {
    setComputerOverWaiting(waitingKey)
    openComputerPane()
  }
  const showComputerPane = () => {
    const appPane = sidePane.isOpen('app') ? appPaneRef.current : null
    if (!appPane?.hasUnsaved()) {
      reopenComputerPane()
      return
    }
    void appPane.flush().then((saved) => {
      if (saved) {
        toast.success('Saved your edits to the draft')
        reopenComputerPane()
        return
      }
      toast.warning("Couldn't save your edits to the draft, so the app stays open", {
        action: { label: 'Show the computer anyway', onClick: reopenComputerPane },
      })
    })
  }
  const closeComputerPane = () => {
    computerPaneDismissed.current = chatId
    closeSidePane('computer')
  }
  const restoreComputerPane = () => {
    if (!active) return
    if (sidePane.isOpen('app') && appPaneRef.current?.hasUnsaved()) window.history.back()
    else reopenComputerPane()
  }
  useHistoryStep(
    '__computerSheet',
    phone && computerPaneOpen,
    closeComputerPane,
    restoreComputerPane,
  )
  const dockOpener = useRef<(computerId: string) => void>(() => undefined)
  useEffect(() => {
    dockOpener.current = (computerId) => {
      if (active && computerId === paneComputerId) showComputerPane()
    }
  })
  useEffect(() => onDockOpen((computerId) => dockOpener.current(computerId)), [])
  useEffect(() => {
    browserOpener.current = (tool) => {
      if (!usesTheBrowser(tool) || !paneComputerId || !session.state.turnInFlight) return
      if (computerPaneDismissed.current === chatId || sidePane.active !== null) return
      openComputerPane()
    }
  })
  const paneAgent = agentPanel ? panelAgent : null
  const openerAgent = panelInParent ? panelAgent : paneAgent
  const panelToggleAgent = panelInParent ? (embeddedIdentity?.id ?? null) : paneAgent
  const conversation = useAgentConversation(client, conversationAgent, chatId, agentProfiles)
  useEffect(() => {
    if (chatId !== startedHere.current) startedHere.current = null
  }, [chatId])
  const earlier = conversation.readOnly && startedHere.current !== chatId
  const hostRunDetails = host?.onRunDetails ?? null
  const openRunDetails = useCallback(
    (runId: string, inChat = false) => {
      if (backgroundRuns) {
        setDetailRunId(runId)
        openSidePane('run')
        return
      }
      openAgentRunDetails(hostRunDetails, panelAgent, runId, inChat)
    },
    [hostRunDetails, panelAgent, backgroundRuns, openSidePane],
  )
  const openRunFacts = useCallback((runId: string) => openRunDetails(runId, true), [openRunDetails])
  const [noteRuns, setNoteRuns] = useState<ReadonlySet<string>>(NO_RUNS)
  const runCards = useRunCards({
    client,
    agentRef: runsAgent,
    scheduleAgent: runsAgent ? (pickerAgent?.slug ?? null) : null,
    sessionId: chatId,
    live: !earlier,
    admin,
    transcript: session.state.items,
    turnInFlight: session.state.turnInFlight,
    backgroundRuns,
    detailRun: runDetail.data,
    reconcile: session.reconcile,
    onAsk: (item) => {
      composerContext.setRun({ runId: item.run_id, headline: replyHeadline(item) })
      textareaRef.current?.focus()
    },
    onDetails: openRunFacts,
    onMissing: openRunDetails,
    onOpenConversation: onCreated,
    coveredRuns: noteRuns,
  })
  const liveSession = useCallback(
    (ref: string) =>
      client.agentConversations(ref).then((listed) => listed.live_session_id ?? null),
    [client],
  )
  const showRunHere = useTopicFirstShowRun({
    topicAgent: isTopic && panelAgent ? agentRef : null,
    runsReady: runsAgent !== null,
    showRun: runCards.showRun,
    liveSession,
    openSession: onCreated,
    onMissing: openRunDetails,
  })
  const runsReady =
    !agentProfiles ||
    (threadKnown && (runsAgent !== null || isTopic || chatId === null) && !session.loading)
  useHostRequest(host?.showRun, (request) => showRunHere(request.id), runsReady)
  const agentWorking =
    (session.state.turnInFlight && !askNotSentYet(session.state)) ||
    runCards.views.some((view) => view.entry.type === 'live')
  const headerAgent = pageAgent ? withLiveWork(pageAgent, agentWorking) : null
  const pageLine =
    headerAgent && !isTopic ? statusLine(headerAgent, pageSummary, new Date(), false) : null
  const pageLoud =
    headerAgent && !isRecipient(headerAgent) && !waitingOnHandoff(headerAgent, pageSummary)
      ? rowStatus(headerAgent)
      : null
  const pageStatus = pageLine
    ? pageLine.split(' · ').map((part, index) => (
        <span key={index} className="chat-thread-header__part">
          {index === 0 && pageLoud ? (
            <>
              <StatusMark tone={pageLoud.tone} bare />{' '}
            </>
          ) : null}
          {index > 0 ? `· ${part}` : part}
        </span>
      ))
    : null
  const readOnly = session.state.readOnly || topicClosed || earlier
  const stuck = chatId !== null && cannotContinue(session.state)
  const setReply = composerContext.setReply
  const replyTo = useCallback(
    (target: BubbleTarget) => {
      flushSync(() =>
        setReply({
          turnId: target.turnId,
          text: clipExcerpt(target.text),
          author: target.own ? 'yourself' : agent.label,
          ...(target.own ? { own: true } : {}),
        }),
      )
      textareaRef.current?.focus()
    },
    [setReply, agent.label],
  )
  useEffect(() => {
    setReply(null)
  }, [chatId, setReply])
  const bubbles = useBubbleReactions({
    client,
    chatId,
    author: agent.label,
    enabled: !readOnly,
    onReply: replyTo,
  })
  const startOverState: StartOverState =
    chatId === null || readOnly || !talkedSinceClear(session.state.items)
      ? 'empty'
      : session.state.turnInFlight
        ? 'busy'
        : 'ready'
  useReportStartOver(workflow, proposeEdits, startOverState)
  useStartOverSend({
    asks: workflowBridge.startOvers,
    send: () => session.send(CLEAR_COMMAND),
  })
  useEffect(() => {
    if (stuck) onCannotContinue?.()
  }, [stuck, onCannotContinue])
  const canConnect = agentChatSetup && panelInParent && canAddConnection(pageAgent) && !readOnly
  const canConnectMine =
    agentChatSetup &&
    !canConnect &&
    chatId !== null &&
    (row?.agent_is_default ??
      railRow?.is_default ??
      (panelInParent ? pageAgent?.is_default : undefined)) === true &&
    !readOnly
  const picked = usePickedConnections(agentChatSetup, chatId, session.state)
  const connectionAgent = pageAgent?.id ?? null
  const reportConnection = host?.onConnectionAvailable
  useEffect(() => {
    if (connectionAgent) reportConnection?.(connectionAgent, canConnect)
  }, [connectionAgent, canConnect, reportConnection])
  const pickRequest = host?.connectionPick
  useHostRequest(canConnect && !pickRequest?.sourceId ? pickRequest : null, () =>
    setTool('connection'),
  )
  useHostRequest(pickRequest?.sourceId ? pickRequest : null, ({ sourceId, fixHref }) => {
    if (!sourceId || !agentChatSetup || readOnly) {
      if (fixHref) (sameOriginParent() ?? window).location.assign(fixHref)
      return
    }
    session
      .ensureChat()
      .then((sessionId) => chatConnectionsClient.card({ sourceId }, sessionId))
      .then(picked.add, () => toast.error('The sign-in could not be shown in the chat. Try again.'))
  })

  const lastAssistant = useRef<string | null>(null)
  const assistantIds = session.state.items.flatMap((item) =>
    item.kind === 'message' && item.message.role === 'assistant' ? [item.message.id] : [],
  )
  lastAssistant.current = assistantIds[assistantIds.length - 1] ?? null
  const lookNext = useLookNext()
  const files = useSessionFiles({
    client,
    chatId,
    lastAssistantId: () => lastAssistant.current,
    onDeck: (file, decks) => deckPane.open(file, decks, true),
  })
  const openPreview = (file: FileRef) => {
    if (!chatId) return
    if (isDeck(file)) deckPane.open(file, files.decks, false)
    else setPreview(previewTargetOf(chatId, file))
  }

  useEffect(() => {
    if (!active) return
    const onPreviewEvent = (event: Event) => {
      const next = asPreviewTarget(chatId, event instanceof CustomEvent ? event.detail : null)
      if (next) setPreview(next)
    }
    document.addEventListener(FILE_PREVIEW, onPreviewEvent)
    return () => document.removeEventListener(FILE_PREVIEW, onPreviewEvent)
  }, [chatId, active])

  const dock = useArtifactDock({
    api,
    brand,
    readerOrigin,
    selection: composerContext.selection,
    setSelection: composerContext.setSelection,
  })
  const createdSubject = useQuery<SessionRow['subject'] | undefined>({
    queryKey: ['chat', 'created-subject', chatId],
    queryFn: () => undefined,
    enabled: false,
    staleTime: Infinity,
    gcTime: Infinity,
  })
  const discuss = useDiscussSubject({
    chatId,
    row,
    createdSubject: createdSubject.data,
    readerOrigin,
    dock,
    sidePane,
    artifacts: session.state.artifacts,
    turnInFlight: session.state.turnInFlight,
    clearSelection: () => composerContext.setSelection(null),
  })
  const starterQuestions = discuss.subject?.suggested_questions ?? []
  const voiceReady = voice?.ready === true
  const voiceAgents = agents.data ?? []
  const voiceCall = useVoiceCall(api, voiceReady, voiceReady && active)
  const refreshAfterCall = useVoiceRefresh(chatId, session.state.turnInFlight, session.reconcile)
  useVoiceFrames(api, voiceReady && (active || voiceCall.view !== null), (frame) => {
    voiceCall.onPresence(frame)
    refreshAfterCall(frame)
  })
  const boundAgentId = row?.agent_id ?? railRow?.agent_id ?? topic.data?.agent_id
  const callAgent =
    pickerAgent ??
    (chatId && boundAgentId
      ? undefined
      : voiceAgents.find((a) =>
          !chatId && agentPick.id ? a.id === agentPick.id : a.is_default === true,
        ))
  const target = callTarget(
    callAgent,
    discuss.subject !== null || isArtifactBound(row),
    voiceCall.available,
  )
  const prefill = useDiscussPrefill({
    chatId,
    ready: !session.loading,
    hasTurns,
    turnInFlight: session.state.turnInFlight,
    value: draft.value,
    setValue: draft.setValue,
    touched,
    skipStarter: starterQuestions.length > 0,
    focus: () => textareaRef.current?.focus(),
  })
  const pinHome = useMemo<PinToHome>(
    () =>
      async ({ sql, title }) => {
        const { reused } = await homeDashboardApi(api).pinFromQuery({ sql, title: title || null })
        return { reused }
      },
    [api],
  )
  const intent = useMemo(() => intentOf(link), [link])
  const start = useDiscussStart({
    api,
    client,
    brand,
    intent,
    onOpen: onCreated,
    onClearLink,
    onNewChat,
    pin: discuss.pin,
    queue: prefill.queue,
    generation: () => touched.current,
  })

  useEffect(() => {
    contextRestore.current = (taken) =>
      composerContext.restore({
        ...taken,
        selection: dock.canRestore(taken.selection) ? taken.selection : null,
      })
  })

  useIdlePrefetch({
    client,
    chatId,
    sessions: sessions.data,
    ready: host === null && !session.loading && active,
    quiet: () => !draft.value.trim() && !session.state.turnInFlight,
  })

  const startNewChat = useCallback(() => {
    if (workflow) return
    journeys.start('chat_new')
    onNewChat()
  }, [journeys, onNewChat, workflow])

  const shortcuts = useComposerShortcuts({
    textareaRef,
    canArm: () => !draft.value && !readOnly && !paused,
    onNewChat: startNewChat,
  })

  const feedback: SendFeedback = async (turnId, verdict, comment) => {
    if (!chatId) throw new Error('No chat to send feedback to')
    try {
      await client.feedback(chatId, turnId, verdict, comment)
    } catch (error: unknown) {
      toast.warning(
        errorStatus(error) === 501
          ? 'Feedback needs the Postgres app-state backend.'
          : "Couldn't send feedback.",
      )
      throw error
    }
  }

  const setDraft = (value: string) => {
    touched.current += 1
    if (!value.trim()) seedRef.current = null
    draft.setValue(value)
  }

  const suggest = {
    disabled: readOnly || paused,
    disabledReason: readOnly
      ? 'This conversation is read-only'
      : paused
        ? 'This agent is paused'
        : undefined,
    onPick: (text: string, turnId: string | null) => {
      touched.current += 1
      seedRef.current = { text, turnId }
      draft.setValue(text)
      textareaRef.current?.focus()
    },
    onSend: (text: string) => submit(text),
    onCardSend: (text: string) => {
      const from = session.currentChatId()
      afterAppSaved(() => {
        if (session.currentChatId() === from) session.sendFromCard(text)
      })
    },
    onResend: (text: string) => afterAppSaved(() => session.send(text)),
    onFocus: () => textareaRef.current?.focus(),
    onSendAction: (text: string, turnId: string | null) => {
      if (attachments.count > 0) {
        if (draft.value.trim() === '') suggest.onPick(text, turnId)
        else {
          toast.info('Send or clear your message and attachments first, then pick this suggestion.')
          textareaRef.current?.focus()
        }
        return
      }
      seedRef.current = { text, turnId }
      submit(text)
    },
  }

  const recordAccept = (sent: string) => {
    const seed = seedRef.current
    seedRef.current = null
    const body = seed && chatId ? acceptBody(seed, sent) : null
    if (body && chatId) client.acceptNextAction(chatId, body).catch(() => undefined)
  }

  const landingAgent = chatId
    ? pickerAgent
    : (agents.data?.find((a) => a.id === agentPick.id) ?? embeddedProfile)
  const landing = useLanding({
    api,
    brand,
    viewerName: viewer.name,
    preview: landingPreview,
    agent: landingAgent,
    topic: isTopic ? { closed: topicClosed } : null,
  })
  const connectionCards = useMemo(
    () =>
      sinceCleared(session.state.items).flatMap((item) =>
        item.kind === 'message'
          ? item.message.parts.flatMap((part) => {
              const card = part.type === 'tool' ? connectionCardOf(part) : null
              return card ? [card] : []
            })
          : [],
      ),
    [session.state.items],
  )
  const connectionCardsLive = useConnectionCardsLive(connectionCards, chatConnectionsClient)
  const approvalLevel = useChatApprovalLevel({
    api,
    agentId: agentId ?? landingAgent?.id ?? embeddedIdentity?.id ?? null,
    isDefault: chatId || !landingAgent ? isDefault : landingAgent.is_default === true,
    known:
      embeddedAgent === null ||
      agentId !== undefined ||
      embeddedIdentity !== undefined ||
      threadKnown,
  })
  const inFlight = session.state.turnInFlight
  useEffect(() => {
    if (!inFlight) return
    const later = window.setTimeout(
      () => void queryClient.invalidateQueries({ queryKey: ['chat', 'sessions'] }),
      800,
    )
    return () => window.clearTimeout(later)
  }, [inFlight, queryClient])
  const lifecycle = useMemo(() => landingApi(api), [api])
  useRailSync({
    chatId,
    hosted: host !== null,
    active,
    sessionsUpdatedAt: sessions.dataUpdatedAt,
    onOpen,
    onNewChat: startNewChat,
    onChange: (change) => {
      void queryClient.invalidateQueries({ queryKey: ['chat', 'sessions'] })
      if (!change.archived) return
      toast.success('Conversation archived')
      if (change.id === chatId) onNewChat()
    },
  })
  useReleaseEmpty({
    chatId,
    releasable:
      chatId !== null &&
      !session.loading &&
      !session.topNotice &&
      !session.line &&
      session.state.items.length === 0 &&
      !session.state.turnInFlight &&
      threadKind !== 'main' &&
      threadKind !== 'topic',
    release: (id) => {
      lifecycle.release(id).then(
        () => void queryClient.invalidateQueries({ queryKey: ['chat', 'sessions'] }),
        () => undefined,
      )
    },
  })
  const topicView = topic.data
  useEffect(() => {
    if (!active || !topicView?.unread || document.visibilityState !== 'visible') return
    lifecycle.markThreadRead(topicView.session_id, topicView.agent_post_seq).then(
      () => void queryClient.invalidateQueries({ queryKey: ['chat', 'rail'] }),
      () => undefined,
    )
  }, [lifecycle, queryClient, topicView, active])
  const mainReadOnOpen = useRef<string | null>(null)
  useEffect(() => {
    if (!active || mainReadOnOpen.current !== chatId) mainReadOnOpen.current = null
    if (!active || !railRow || document.visibilityState !== 'visible') return
    if (mainReadOnOpen.current === railRow.session_id) return
    mainReadOnOpen.current = railRow.session_id
    if (railRow.agent_post_seq <= railRow.read_seq) return
    lifecycle.markMainRead(railRow.agent_id, railRow.agent_post_seq).then(
      () => {
        void queryClient.invalidateQueries({ queryKey: ['chat', 'rail'] })
        document.dispatchEvent(new CustomEvent(AGENT_CONVERSATIONS_UPDATED))
        reloadRail()
      },
      () => undefined,
    )
  }, [lifecycle, queryClient, railRow, active, chatId])
  const started =
    session.state.items.some(
      (item) =>
        item.kind === 'notice' ||
        (item.kind === 'message' && (item.message.role === 'user' || chatId !== null)),
    ) ||
    picked.count > 0 ||
    !!session.topNotice ||
    session.state.turnInFlight ||
    runCards.views.length > 0
  const handingOff = handoff !== null && !started
  const newThread =
    (handingOff || started) && embeddedAgent === null && workflow === undefined && !readOnly
  const handoffState = useMemo(
    () =>
      handoff === null
        ? null
        : transcriptReducer(emptyTranscript, {
            type: 'send',
            clientMsgId: 'handoff',
            text: handoff,
            at: new Date().toISOString(),
          }),
    [handoff],
  )
  useEffect(() => {
    if (started && handoff !== null) setHandoff(null)
  }, [started, handoff])
  const mode = landingMode({ workflow, embeddedAgent, started: started || handingOff })
  const showLanding = mode !== 'none'
  const firstPromptsAgent =
    embeddedAgent !== null && !started && !handingOff && !showLanding ? embeddedProfile : null

  const [mainUnreachable, setMainUnreachable] = useState(false)
  const lookingForMain = usePaneMainConversation({
    client,
    chatId,
    agentRef: embeddedAgent,
    conversations: agentConversations,
    profiles: agentProfiles,
    profilePending: agentsPending,
    profile: embeddedProfile,
    onOpen: (id) => {
      draft.claim(id)
      onCreated(id)
    },
    onUnreachable: setMainUnreachable,
  })
  const modelChoice = useModelChoice({
    client,
    chatId,
    row,
    agentModel:
      (
        agents.data?.find((a) => a.id === agentPick.id) ??
        embeddedProfile ??
        agents.data?.find((a) => a.is_default === true)
      )?.model ?? null,
    lastAnswerAt: lastAnswerAt(
      session.state.items.flatMap((item) => (item.kind === 'message' ? [item.message] : [])),
      row?.last_message_at,
    ),
    streaming: session.state.turnInFlight,
    off: readOnly || paused || agentsPending || lookingForMain,
  })
  const modelAsking = modelChoice.asking !== null
  const cancelModelSwitch = modelChoice.cancel
  useEffect(() => {
    if (session.state.turnInFlight && modelAsking) cancelModelSwitch()
  }, [session.state.turnInFlight, modelAsking, cancelModelSwitch])
  useEffect(() => {
    modelRef.current = modelChoice
  })

  const paneAgentId = panelInParent
    ? (embeddedIdentity?.id ?? (agentsPending ? null : embeddedAgent))
    : null
  const contentLoading = session.loading || lookingForMain
  lockedRef.current = readOnly || paused || contentLoading
  const transcriptShown = !contentLoading
  useSessionReport(
    paneAgentId,
    shownSession({
      chatId,
      lookingForMain,
      threadKnown,
      isTopic,
      ownThread: conversationAgent !== null,
      conversationSettled: conversation.settled,
      readOnly: conversation.readOnly,
      liveSessionId: conversation.liveSessionId,
    }),
    host?.onSession ?? null,
  )
  const runsAtEnd = useMemo(
    () =>
      runCards.settled && transcriptShown
        ? placeRuns(
            runCards.views.map((view) => view.entry),
            session.state.items,
          ).has(END)
        : null,
    [runCards.settled, runCards.views, transcriptShown, session.state.items],
  )
  useEffect(() => {
    if (chatId && runsAtEnd !== null) rememberTailHint(chatId, runsAtEnd)
  }, [chatId, runsAtEnd])
  const runsSettled = runCards.settled || (chatId !== null && tailHintFor(chatId) === false)
  const historyPainted =
    transcriptShown &&
    runsSettled &&
    !approvalLevel.pending &&
    connectionCardsLive &&
    computersSettled
  useHistoryPaintedReport(chatId, historyPainted, host?.onHistoryPainted ?? null)
  const cardsOpen = Object.values(session.state.decisions).some(
    (card) => card.kind !== 'admin_change' && card.decision === null,
  )
  const signInBlocked = readOnly || paused || session.state.turnInFlight
  const signedInSource = historyPainted && !signInBlocked ? returnedSignIn(chatId) : null
  const signInLive = useRef({
    chatId,
    items: picked.state.items,
    blocked: true,
    send: session.sendFromCard,
  })
  signInLive.current = {
    chatId,
    items: picked.state.items,
    blocked: signInBlocked,
    send: session.sendFromCard,
  }
  useEffect(() => {
    if (!chatId || !signedInSource) return
    let cancelSecond = () => {}
    const cancelFirst = afterNextPaint(() => {
      cancelSecond = afterNextPaint(() => {
        if (signInLive.current.blocked) return
        void queryClient
          .fetchQuery({
            queryKey: connectionCardKey(chatId, signedInSource),
            queryFn: () => chatConnectionsClient.card({ sourceId: signedInSource }, chatId),
            staleTime: 30_000,
          })
          .then(
            (card: ConnectionCard) => card.name,
            () => null,
          )
          .then((name) => {
            const live = signInLive.current
            if (live.chatId !== chatId || live.blocked || !takeSignIn(chatId, signedInSource))
              return
            const text = signInMessage(live.items, chatId, signedInSource, name)
            if (text) live.send(text)
          })
      })
    })
    return () => {
      cancelFirst()
      cancelSecond()
    }
  }, [chatId, signedInSource, queryClient, chatConnectionsClient])
  const [cardDecisions, setCardDecisions] = useState<{
    chatId: string | null
    decisions: CardDecision[]
  }>({ chatId, decisions: [] })
  const settingsChangesClient = useMemo(
    () => ({
      ...settingsChangesApi(api),
      onDecided: (decision: CardDecision) =>
        setCardDecisions((current) => ({
          chatId,
          decisions:
            current.chatId === chatId ? addDecision(current.decisions, decision) : [decision],
        })),
    }),
    [api, chatId],
  )
  const decisionsWaiting =
    cardDecisions.chatId === chatId && cardDecisions.decisions.length > 0
      ? cardDecisions.decisions
      : null
  const decisionsBlocked = signInBlocked || cardsOpen
  const decisionsReady = historyPainted && !decisionsBlocked ? decisionsWaiting : null
  const decisionsLive = useRef({
    blocked: true,
    send: session.sendFromCard,
    agentId: boundAgentId,
    maxChars: messageMaxChars,
  })
  decisionsLive.current = {
    blocked: decisionsBlocked,
    send: session.sendFromCard,
    agentId: boundAgentId,
    maxChars: messageMaxChars,
  }
  useEffect(() => {
    if (!chatId || !decisionsReady) return
    let cancelSecond = () => {}
    const cancelFirst = afterNextPaint(() => {
      cancelSecond = afterNextPaint(() => {
        const live = decisionsLive.current
        if (live.blocked) return
        setCardDecisions({ chatId, decisions: [] })
        const text = decisionMessage(decisionsReady, live.agentId, live.maxChars)
        if (text) live.send(text)
      })
    })
    return () => {
      cancelFirst()
      cancelSecond()
    }
  }, [chatId, decisionsReady])
  useArtifactsReport(
    lookNext ? paneAgentId : null,
    chatId,
    transcriptShown ? session.state.artifacts : NO_ARTIFACTS,
    discuss.dockAvailable,
    saves.entries,
    host?.onArtifacts ?? null,
  )
  const [parentPublishing, setParentPublishing] = useState<SessionFile | null>(null)
  const fileActions = useRef({
    openPreview,
    save: saves.save,
    discuss,
    artifacts: session.state.artifacts,
  })
  fileActions.current = {
    openPreview,
    save: saves.save,
    discuss,
    artifacts: session.state.artifacts,
  }
  useHostRequest(lookNext ? host?.fileAction : null, ({ request }) => {
    const now = fileActions.current
    if (request.action === 'beside') {
      const item = now.artifacts.find(
        (row) =>
          row.artifact_id === request.artifactId && (row.share_id ?? null) === request.shareId,
      )
      if (item && now.discuss.dockAvailable && targetFrom(item, readerOrigin) !== null)
        now.discuss.showBeside(item)
      return
    }
    if (request.action === 'preview') now.openPreview(request.file)
    else if (request.action === 'save') now.save(request.file, 'chip')
    else setParentPublishing(request.file)
  })

  const embeddedGreeting =
    chatId === null && !lookingForMain ? (embeddedProfile?.greeting?.trim() ?? '') : ''
  const greetedFor = useRef<string | null>(null)
  const localReply = session.localReply
  useEffect(() => {
    if (chatId !== null) greetedFor.current = null
  }, [chatId])
  useEffect(() => {
    if (!embeddedGreeting || !embeddedAgent || greetedFor.current === embeddedAgent) return
    greetedFor.current = embeddedAgent
    localReply(embeddedGreeting)
  }, [embeddedAgent, embeddedGreeting, localReply])

  const [gap, setGap] = useState<{
    chatKey: string | null
    asked: string
    question: string
    candidates: StackCandidate[]
  } | null>(null)
  const nudge = useNotifyNudge({
    chatId,
    turnInFlight: session.state.turnInFlight,
    answerStarted: answerStarted(session.state),
    client: lifecycle,
  })
  const offerWaiting = Object.values(session.state.decisions).some((card) => card.decision === null)
  const { offer: questionOffer, noneFor: questionNoneFor } = useQuestionOffer({
    enabled: questionOffers && !readOnly,
    chatId,
    turnInFlight: session.state.turnInFlight,
    waiting: offerWaiting,
    items: session.state.items,
    client,
  })
  const decisionOffer = useDecisionOffer({
    enabled: decisionOffers && !readOnly,
    chatId,
    turnInFlight: session.state.turnInFlight,
    waiting: offerWaiting,
    items: session.state.items,
    questionFirst: questionOffers && !readOnly,
    questionNoneFor,
    client: decisionClient,
  })
  const [hiddenOffer, setHiddenOffer] = useState<string | null>(null)
  const shownDecisionOffer =
    decisionOffer?.offer &&
    chatId &&
    hiddenOffer !== `${chatId}:${decisionOffer.offer.offer_id}` &&
    !isDecisionOfferHidden(chatId, decisionOffer.offer.offer_id)
      ? decisionOffer.offer
      : null
  useWelcomeTour({
    eligible:
      chatId === null &&
      embeddedAgent === null &&
      workflow === undefined &&
      landing.loaded &&
      landing.newcomer &&
      !landing.setupPending,
    textareaRef,
  })

  const afterAppSaved = (deliver: () => void) => {
    const pane = appPaneRef.current
    if (!pane?.hasUnsaved()) {
      deliver()
      return
    }
    void pane.flush().then((saved) => {
      if (saved) toast.success('Saved your edits to the draft before sending')
      else toast.warning("Couldn't save your edits to the draft before sending")
      deliver()
    })
  }

  const submit = (
    text: string,
    gapChecked = false,
    reuse?: string,
    takenOverride?: TakenAttachments,
  ) => {
    flushDeletes(false)
    dismissTourIfShowing()
    const deliverToAgent = () => {
      recordAccept(text)
      const asked = codeAsk
      if (asked) setCodeAsk(null)
      const view =
        text.trimStart().startsWith('/') || splitViewContext(text)
          ? null
          : pendingViewContext(chatId)
      if (view || splitViewContext(text)) markViewContextSent(chatId)
      session.send(
        withViewContext(asked ? withAskContext(text, asked) : text, view),
        takenOverride ?? attachments.take(),
        composerContext.take(text.trim() !== '', text),
        reuse,
      )
      if (embeddedAgent === null && workflow === undefined && landing.greetIfNew()) {
        session.localReply(greetingFor(brand))
      }
    }
    const sendToAgent = () => afterAppSaved(deliverToAgent)
    const carriesFiles = takenOverride ? !isEmptyTaken(takenOverride) : attachments.count > 0
    if (bypassesOnboarding(workflow)) {
      sendToAgent()
      return
    }
    const offerGap = () => {
      if (gapChecked || carriesFiles || !landing.needsStack) {
        sendToAgent()
        return
      }
      void stack.browse().then((items) => {
        const candidates = gapCandidates(items)
        if (!candidates.length) {
          sendToAgent()
          return
        }
        const asked = session.localExchange(text, GAP_INTRO)
        setGap({ chatKey: chatId, asked, question: text, candidates })
      }, sendToAgent)
    }
    if (carriesFiles || !addSubject(text)) {
      offerGap()
      return
    }
    void runAddCommand(stack, text).then(
      (reply) => (reply ? session.localExchange(text, reply) : offerGap()),
      offerGap,
    )
  }

  const addFromGap = async (question: string, asked: string, picks: readonly StackCandidate[]) => {
    const results = await Promise.allSettled(
      picks.map((pick) => stack.subscribe(pick.resource_type, pick.id)),
    )
    if (!results.some((result) => result.status === 'fulfilled')) {
      toast.error("Couldn't add those packages. Try again.")
      return false
    }
    await stack.markStackSetup()
    landing.stackDone()
    setGap(null)
    session.localReply(gapDone(results.filter((r) => r.status === 'fulfilled').length))
    submit(question, true, asked)
    return true
  }

  const pickStarter = (starter: Starter) => {
    const action = starterAction(starter)
    if (action.kind === 'send') {
      submit(action.text)
      return
    }
    setDraft(action.text)
    requestAnimationFrame(() => {
      const box = textareaRef.current
      box?.focus()
      box?.setSelectionRange(action.select[0], action.select[1])
    })
  }

  const bootTool = (action: UploadAction) => {
    setTool(action)
  }
  const linkedAgent =
    embeddedAgent === null && chatId === null && !link.artifact && !link.action_preview
      ? (link.agent ?? null)
      : null
  useBootHandoffs({
    chatId,
    ready: !session.loading,
    question: link.q,
    holdQuestion: linkedAgent !== null,
    value: draft.value,
    setValue: setDraft,
    setAbout: composerContext.setAbout,
    addFiles: attachments.addFiles,
    submit: (text) => submit(text),
    openTool: bootTool,
    clearQuestion: onClearQuestion,
    focus: () => textareaRef.current?.focus(),
    settled: (sending) => {
      if (!sending) setHandoff(null)
    },
  })
  const [designerQueue, setDesignerQueue] = useState<DesignerQueue | null>(null)
  const designerWorking = session.state.turnInFlight || contentLoading
  const sendToDesigner = (text: string, fromComposer = false) => {
    if (!designerWorking) {
      submit(text, false, undefined, fromComposer ? undefined : EMPTY_TAKEN)
      return
    }
    const taken = fromComposer ? attachments.take() : EMPTY_TAKEN
    setDesignerQueue((prev) => queueDesignerPrompt(prev, text, taken))
  }
  const submitLatest = useRef(submit)
  useEffect(() => {
    submitLatest.current = submit
  })
  useEffect(() => {
    if (!proposeEdits || designerWorking || designerQueue === null) return
    setDesignerQueue(null)
    submitLatest.current(designerQueue.text, false, undefined, designerQueue.taken)
  }, [proposeEdits, designerWorking, designerQueue])
  const unqueue = () => {
    if (designerQueue === null) return
    setDesignerQueue(null)
    attachments.restore(designerQueue.taken)
    setDraft(draft.value.trim() ? `${designerQueue.text}\n\n${draft.value}` : designerQueue.text)
    requestAnimationFrame(() => textareaRef.current?.focus())
  }
  useDesignerAsks({
    asks: workflowBridge.asks,
    ready: !session.loading,
    take: workflowBridge.takeAsk,
    prefill: (text) => {
      const next = withPrefill(draft.value, text)
      setDraft(next)
      requestAnimationFrame(() => {
        const box = textareaRef.current
        box?.focus()
        box?.setSelectionRange(next.length, next.length)
      })
    },
    send: (text) => sendToDesigner(text),
  })
  useAgentLink({
    agentRef: linkedAgent,
    question: link.q,
    settled: !agentsPending,
    agents: agents.data,
    conversations: agentConversations,
    client,
    pick: pickAgent,
    clear: onClearAgent,
    open: onCreated,
    seedHere: (question) => {
      const next = draft.value ? seededDraft(question, draft.value) : question
      if (next !== null) setDraft(next)
      textareaRef.current?.focus()
    },
    seedIn: (sessionId, question) => seedComposerDraft(viewer.email ?? '', sessionId, question),
  })

  const badAnswer: SendBadAnswer = async (turnId, question, detail) => {
    if (!chatId) throw new Error('No chat to send feedback to')
    try {
      await client.feedback(chatId, turnId, 'down', detail.comment || undefined, detail.reasons)
      if (detail.tellAdmins)
        await client.reportWrongAnswer(
          reportedQuestion(question),
          adminReport(detail, { chatId, turnId }),
        )
    } catch (error: unknown) {
      toast.warning(
        errorStatus(error) === 501
          ? 'Feedback needs the Postgres app-state backend.'
          : "Couldn't send feedback.",
      )
      throw error
    }
    toast.success(
      detail.tellAdmins ? 'Thanks. The admins got your report.' : 'Thanks for the feedback.',
    )
    if (detail.fix && !readOnly && !paused) session.sendFromCard(fixRequest(detail))
  }

  const lastQuestion = history[history.length - 1]
  const askAgain = lastQuestion && !readOnly ? () => session.send(lastQuestion) : null
  const failedNotice = failedTurnNotice(picked.state, row?.status, askAgain, brand)
  const shownItems = proposeEdits ? withoutPendingClear(picked.state.items) : picked.state.items
  const clearing = shownItems !== picked.state.items
  const shownState = failedNotice
    ? {
        ...picked.state,
        items: [...shownItems, { kind: 'notice' as const, notice: failedNotice }],
      }
    : clearing
      ? { ...picked.state, items: shownItems }
      : picked.state

  const collab = useCollabMenu({ api, chatId: readOnly ? null : chatId, title })
  const topicsChanged = () => {
    void queryClient.invalidateQueries({ queryKey: ['chat', 'rail'] })
    reloadRail()
    document.dispatchEvent(new CustomEvent(AGENT_CONVERSATIONS_UPDATED))
  }
  const openMainConversation = () => {
    const main = rail.data?.find((r) => r.agent_id === agentId)
    if (main) onOpen(main.session_id)
    else host?.onSession(null, false)
  }
  const deleteTopic = useMutation({
    mutationFn: () => conversationApi.deleteTopic(chatId ?? ''),
    onSuccess: () => {
      setDeletingTopic(false)
      topicsChanged()
      openMainConversation()
    },
    meta: { success: 'Topic deleted.', errorShownInline: true },
  })
  const continueTopic = useMutation({
    mutationFn: (turnId: string) => conversationApi.continueTopic(chatId ?? '', turnId),
    onSuccess: (created) => {
      topicsChanged()
      onOpen(created.session_id, true)
    },
    onError: (error) => toast.warning(continueTopicError(error)),
    meta: { success: 'Topic started from that answer.', errorShownInline: true },
  })
  const canContinueTopic =
    agentTopics &&
    agentId !== undefined &&
    chatId !== null &&
    (threadKind === 'main' || threadKind === 'topic')
  const topicMenu = {
    topicsOn: agentTopics && agentId !== undefined && chatId !== null,
    kind: threadKind,
    closed: topicClosed,
    onNew: () =>
      void startTopic(agentId ?? '', (created) => {
        topicsChanged()
        onOpen(created.session_id, true)
      }),
    onRename: () => setRenaming(true),
    onDone: () =>
      patchTopic.mutate(
        { closed: true },
        {
          onSuccess: () => {
            topicsChanged()
            openMainConversation()
          },
          onError: (error) =>
            toast.warning(
              topicErrorMessage(error, 'The topic could not be marked done. Try again.'),
            ),
        },
      ),
    onDelete: () => setDeletingTopic(true),
    onMain: openMainConversation,
  }
  const pageMenu = host && pageAgent ? agentPageMenu(pageAgent, host.actions) : []
  const menuItems: OverflowMenuItem[] = chatId
    ? [
        ...topicMenuHead(topicMenu),
        ...collab.items,
        {
          label: 'Copy transcript',
          onSelect: () => void copyTranscript(client, chatId, title, agent.label, newestFirst),
        },
        ...pageMenu.map((item, i) => (i === 0 ? { ...item, separator: true } : item)),
        ...topicMenuTail(topicMenu),
      ]
    : pageMenu
  const menu =
    contentLoading || titlePending
      ? menuItems.map((item) => ({ ...item, disabled: true, disabledReason: MENU_WAITS }))
      : menuItems

  const decisionHandlers: DecisionHandlers = {
    brand: agent.label,
    client,
    memory: userMemory?.on === true,
    focusComposer: () => textareaRef.current?.focus(),
    onApproval: session.decide,
    onAdminChange: session.decideAdminChange,
    onAnswer: session.answer,
    onDismiss: session.dismissQuestion,
  }
  const pendingDecisions = Object.values(session.state.decisions).filter(
    (card) => card.decision === null,
  )

  const discussing = discuss.subject !== null || discuss.dataAppSubject !== null
  const subjectStarters =
    discuss.subject && starterQuestions.length > 0 && !hasTurns ? (
      <div className="tw:w-full tw:text-left">
        <StarterQuestions
          questions={starterQuestions}
          onPick={(text) => {
            touched.current += 1
            seedRef.current = null
            draft.setValue(text)
            textareaRef.current?.focus()
          }}
        />
      </div>
    ) : null

  const composer = (
    <Composer
      value={draft.value}
      onValueChange={setDraft}
      onSend={proposeEdits ? (text) => sendToDesigner(text, true) : submit}
      onStop={session.stop}
      onSteer={session.canSteer ? session.steer : undefined}
      steeringPending={session.steeringPending}
      onFocus={session.prewarm}
      quietPreparation={prepareConversation}
      preparationPending={preparing}
      onEscape={shortcuts.arm}
      textareaRef={textareaRef}
      streaming={session.state.turnInFlight}
      working={session.state.turnInFlight && !askNotSentYet(session.state)}
      busy={false}
      sendWhileAnswering={sendWhileAnswering || proposeEdits}
      readOnly={readOnly}
      paused={paused}
      sendHeld={contentLoading && !proposeEdits}
      queued={
        proposeEdits && designerQueue !== null
          ? {
              text: designerQueue.text,
              label: DESIGNER_QUEUED,
              artifacts: designerQueue.taken.artifacts.length,
              onCancel: unqueue,
            }
          : null
      }
      waitingOn={waitingOn(session.state)}
      history={history}
      api={api}
      canMentionPeople={admin}
      canMentionAgents={discuss.subject === null && !isArtifactBound(row)}
      selfAgentId={agentId ?? landingAgent?.id ?? embeddedIdentity?.id ?? null}
      brand={brand}
      chatId={chatId}
      sessions={sessions.data ?? []}
      attachments={attachments}
      context={composerContext}
      codeAsk={codeAsk ? { label: codeAsk.label, onRemove: () => setCodeAsk(null) } : null}
      memory={{
        ...memory,
        toggle: () => {
          session.invalidatePreparation()
          memory.toggle()
        },
      }}
      memoryNotes={userMemory?.notes ?? 0}
      slash={slash}
      mediaUpload={mediaUpload}
      maxChars={messageMaxChars}
      canArtifacts={canArtifacts.data === true}
      connect={canConnect ? 'agent' : canConnectMine ? 'mine' : null}
      wide={showLanding && mode === 'generic'}
      dragActive={drop.isDragActive}
      idlePlaceholder={
        topicClosed
          ? 'This topic is done'
          : mode === 'designer'
            ? 'Describe the change you want…'
            : showLanding
              ? discuss.subject
                ? 'Ask about this artifact…'
                : discuss.dataAppSubject
                  ? 'Ask about this app…'
                  : (landing.view.placeholder ??
                    `Ask ${landingAgent && !landingAgent.is_default && landingAgent.name ? landingAgent.name : agent.label} anything…`)
              : firstPromptsAgent
                ? `Ask ${agent.label} anything…`
                : null
      }
      dialog={tool === 'artifact' && canArtifacts.data !== true ? null : tool}
      onDialogChange={setTool}
      approvals={<ApprovalLevelPicker level={approvalLevel.level} failed={approvalLevel.failed} />}
      model={<ModelPicker choice={modelChoice} busy={session.state.turnInFlight} />}
      call={
        target ? (
          <CallButton
            name={target.name}
            disabledReason={
              voiceCall.view !== null && voiceCall.view.phase !== 'ended'
                ? 'A call is already in progress.'
                : undefined
            }
            onCall={() =>
              voiceCall.start(target.slug, target.name, hasTurns && chatId ? chatId : null)
            }
          />
        ) : undefined
      }
    />
  )
  const connectionPicker =
    tool === 'connection' && (canConnect || canConnectMine) ? (
      <ConnectionPickerDialog
        client={chatConnectionsClient}
        agentName={agent.label}
        mine={!canConnect}
        session={session.ensureChat}
        onPicked={picked.add}
        onClose={() => setTool(null)}
      />
    ) : null

  const artifactDock = discuss.dockAvailable
    ? {
        can: (item: ConversationArtifact) => targetFrom(item, readerOrigin) !== null,
        show: discuss.showBeside,
      }
    : null

  const page = (
    <div
      {...drop.getRootProps({ ref: viewport.ref })}
      style={host ? undefined : { height: viewport.height }}
      className={
        host
          ? 'tw:flex tw:min-h-0 tw:flex-1 tw:flex-col tw:overflow-hidden'
          : 'tw:flex tw:min-h-0 tw:flex-col tw:overflow-hidden'
      }
    >
      {connectionPicker}
      {chatId && parentPublishing && (
        <PublishFileDialog
          api={api}
          client={client}
          chatId={chatId}
          file={parentPublishing}
          publicLinks={publicLinks}
          onClose={() => setParentPublishing(null)}
        />
      )}
      <ChatLayout
        sideKind={
          (sidePane.isOpen('agent') && paneAgent !== null) ||
          computerPaneOpen ||
          (chatId !== null &&
            (sidePane.isOpen('artifact') ||
              (sidePane.isOpen('files') && !(lookNext && panelInParent)) ||
              (sidePane.isOpen('deck') && deckPane.target !== null) ||
              (sidePane.isOpen('citation') && citationPane.claim !== null) ||
              (sidePane.isOpen('document') && documentPane.document !== null) ||
              (sidePane.isOpen('app') && appPreview.state !== null))) ||
          (backgroundRuns && sidePane.isOpen('run') && detailRunId !== null)
            ? sidePane.active
            : null
        }
        side={
          <>
            <ArtifactDock
              dock={dock}
              open={sidePane.isOpen('artifact')}
              onHide={discuss.hideDock}
              api={api}
              nearbyOn={nearbyEnabled}
            />
            {chatId && lookNext && !panelInParent && (
              <ConversationFilesPanel
                key={chatId}
                api={api}
                client={client}
                chatId={chatId}
                artifacts={session.state.artifacts}
                dock={artifactDock}
                files={files}
                saves={saves}
                publicLinks={publicLinks}
                open={sidePane.isOpen('files')}
                onOpenChange={(next) => sidePane.set('files', next)}
                onPreview={openPreview}
              />
            )}
            {chatId && !lookNext && (
              <SessionFilesPanel
                api={api}
                client={client}
                chatId={chatId}
                files={files}
                saves={saves}
                publicLinks={publicLinks}
                open={sidePane.isOpen('files')}
                onOpenChange={(next) => sidePane.set('files', next)}
                onPreview={openPreview}
              />
            )}
            {sidePane.isOpen('deck') && <DeckPane api={api} pane={deckPane} />}
            {sidePane.isOpen('citation') && (
              <CitationPanel pane={citationPane} chatId={chatId} onOpenPreview={setPreview} />
            )}
            {sidePane.isOpen('document') && (
              <DocumentPreviewPanel
                pane={documentPane}
                onAsk={
                  readOnly
                    ? undefined
                    : (document) => {
                        referToRow(chatId, chosenFilesContext([document]))
                        textareaRef.current?.focus()
                      }
                }
                onOpenPreview={setPreview}
              />
            )}
            {!host && appPaneDirty && sidePane.isOpen('app') ? (
              <LeaveGuard
                dirty
                copy={{
                  title: 'Discard unsaved edits?',
                  body: 'Edits you have not saved will be lost.',
                  confirmLabel: 'Discard',
                }}
              />
            ) : null}
            {sidePane.isOpen('app') && (
              <AppPreviewPane
                preview={appPreview}
                api={api}
                turnInFlight={session.state.turnInFlight}
                handleRef={appPaneRef}
                onDirtyChange={setAppPaneDirty}
                onSendToAgnes={(text) => submit(text)}
                onAsk={(context) => {
                  setCodeAsk(context)
                  textareaRef.current?.focus()
                }}
              />
            )}
            {sidePane.isOpen('agent') && paneAgent && (
              <AgentPane api={api} agentId={paneAgent} onClose={() => sidePane.close('agent')} />
            )}
            {computerPaneOpen && paneComputerId && (
              <ComputerPane
                computerId={paneComputerId}
                follow={{ sessionId: chatId, agentId }}
                onClose={closeComputerPane}
                onBackToWaiting={
                  phone && waitingKey !== '' ? () => setComputerOverWaiting(null) : undefined
                }
              />
            )}
            {backgroundRuns && sidePane.isOpen('run') && detailRunId && (
              <SidePanel
                docked
                open
                title="Run details"
                onOpenChange={(open) => {
                  if (!open) sidePane.close('run')
                }}
              >
                {runDetail.isPending ? (
                  <StateView state="loading" message="Loading run…" />
                ) : runDetail.isError ? (
                  <StateView
                    state="failed"
                    message="Could not load this run."
                    action={
                      <Button
                        variant="secondary"
                        size="small"
                        onClick={() => void runDetail.refetch()}
                      >
                        Try again
                      </Button>
                    }
                  />
                ) : runCards.detail ? (
                  <RunCard
                    api={api}
                    card={runCards.detail.card}
                    on={runCards.detail.handlers}
                    reveal
                  />
                ) : null}
              </SidePanel>
            )}
          </>
        }
      >
        {collab.dialogs}
        {!proposeEdits && (chatId || embeddedIdentity || newThread) && (
          <div className="chat-gutter tw:px-4 tw:pt-4">
            <ThreadHeader
              leading={host?.onBack ? <BackToAgents onBack={host.onBack} /> : undefined}
              title={
                newThread && !chatId
                  ? headerTitle
                  : threadHeaderTitle({
                      workflow,
                      chatId,
                      embeddedAgent,
                      title: headerTitle,
                      agentLabel: agent.label,
                      topic: isTopic,
                    })
              }
              showChip={
                (chatId !== null || newThread) &&
                !embeddedAgent &&
                workflow === undefined &&
                !identityPending
              }
              agent={agent}
              artifactBound={isArtifactBound(row)}
              shared={sharedLine}
              unavailableTools={unavailableToolsText(sharedTools.data ?? 0)}
              memoryOff={memory.headerOff}
              menu={menu}
              titleOpensAgent={embeddedAgent !== null && !(panelInParent && host?.panelOpen)}
              agentHref={
                !agent.isDefault && !embeddedAgent && agentId
                  ? `/agents?open=${encodeURIComponent(agentId)}`
                  : null
              }
              askedIn={
                discuss.askedInApp
                  ? {
                      title: dataAppTitle(discuss.askedInApp.title),
                      href: subjectHref(discuss.askedInApp.url),
                    }
                  : null
              }
              onOpenAgent={
                openerAgent
                  ? panelInParent
                    ? () => host?.onPanel(true)
                    : () => sidePane.open('agent')
                  : null
              }
              status={panelInParent ? pageStatus : undefined}
              secondaryAction={
                chatId || panelAgent ? (
                  <>
                    {chatId && panelInParent && panelAgent && (
                      <ConversationHistory
                        agentId={panelAgent}
                        currentId={chatId}
                        onPick={(item) => onOpen(item.id, !item.live)}
                        topicsOn={agentTopics}
                        onPickTopic={(sessionId) => onOpen(sessionId, true)}
                      />
                    )}
                    {chatId && !lookNext && (
                      <FilesButton
                        count={files.count}
                        open={sidePane.isOpen('files')}
                        onClick={() => sidePane.set('files', !sidePane.isOpen('files'))}
                      />
                    )}
                  </>
                ) : undefined
              }
              panelToggle={
                (chatId && lookNext && !panelInParent) || panelToggleAgent || paneComputerId ? (
                  <>
                    {chatId && lookNext && !panelInParent && (
                      <FilesPanelButton
                        count={files.count + session.state.artifacts.length}
                        open={sidePane.isOpen('files')}
                        onClick={() => sidePane.set('files', !sidePane.isOpen('files'))}
                      />
                    )}
                    {paneComputerId && (
                      <ComputerPaneButton
                        open={computerPaneOpen}
                        onClick={computerPaneOpen ? closeComputerPane : showComputerPane}
                      />
                    )}
                    {panelToggleAgent && (
                      <AgentPanelButton
                        open={panelInParent ? host?.panelOpen === true : sidePane.isOpen('agent')}
                        onClick={
                          panelInParent
                            ? () => host?.onPanel('toggle')
                            : () => sidePane.set('agent', !sidePane.isOpen('agent'))
                        }
                      />
                    )}
                  </>
                ) : undefined
              }
            />
          </div>
        )}
        {panelInParent && pageAgent && !isTopic && (
          <AgentProblemsNote api={api} admin={admin} onCovered={setNoteRuns} />
        )}
        {chatId && (
          <div
            className="tw:mx-auto tw:flex tw:w-full tw:flex-col tw:gap-2 tw:px-4 tw:pt-2 tw:empty:hidden chat-gutter"
            style={chatColumn}
          >
            <ToolsNote
              key={chatId}
              snapshot={session.toolsNote}
              isDefaultAgent={isDefault}
              onConnect={
                agentChatSetup
                  ? (sourceId, fallbackHref) => {
                      const page = sameOriginParent() ?? window
                      chatConnectionsClient.card({ sourceId }, chatId).then(
                        (card) =>
                          page.location.assign(
                            card.kind === 'connect' && card.href ? card.href : fallbackHref,
                          ),
                        () => page.location.assign(fallbackHref),
                      )
                    }
                  : undefined
              }
            />
            {discuss.subject && (
              <DiscussSubject
                title={subjectTitle(discuss.subject.title)}
                href={httpHref(discuss.subject.url)}
                version={discuss.shownVersion}
                foldLabel={prefill.foldLabel}
                onDock={discuss.dockAvailable && !discuss.paneOpen ? discuss.reopen : null}
                onNewConversation={
                  discuss.discuss && discuss.subjectTarget
                    ? () => start.newConversation(discuss.subjectTarget)
                    : null
                }
                newBusy={start.starting}
              />
            )}
            {discuss.dataAppSubject && (
              <DiscussSubject
                title={dataAppTitle(discuss.dataAppSubject.title)}
                href={subjectHref(discuss.dataAppSubject.url)}
                version={null}
                foldLabel={null}
                onDock={null}
                onNewConversation={null}
                newBusy={false}
              />
            )}
            {prefill.actionNote && (
              <ActionNote label={prefill.actionNote.label} agent={prefill.actionNote.agent} />
            )}
            {discuss.legacy && (
              <LegacyCompanionNote
                brand={brand}
                busy={start.continuing}
                onContinue={() => start.continueLegacy(chatId)}
              />
            )}
            {!showLanding && subjectStarters}
            {!lookNext && session.state.artifacts.length > 0 && (
              <ArtifactsStrip items={session.state.artifacts} dock={artifactDock} />
            )}
            {session.state.companionClosed !== null && (
              <ChatNotice
                tone="error"
                action={
                  discuss.discuss ? (
                    <Button
                      variant="secondary"
                      size="small"
                      onClick={() => start.closedRestart(discuss.subjectTarget)}
                    >
                      Start a new conversation
                    </Button>
                  ) : undefined
                }
              >
                {discuss.discuss
                  ? refusalCopy(session.state.companionClosed, discuss.subject?.title)
                  : chatErrorCopy(brand, '', 'companion_access')}
              </ChatNotice>
            )}
            {paused && pickerAgent && (
              <ChatNotice tone="warn">{pausedLine(pickerAgent)}</ChatNotice>
            )}
            {topicClosed && (
              <ChatNotice
                tone="info"
                action={
                  <Button
                    variant="secondary"
                    size="small"
                    onClick={() =>
                      patchTopic.mutate(
                        { closed: false },
                        {
                          onError: (error) =>
                            toast.warning(
                              topicErrorMessage(
                                error,
                                'The topic could not be reopened. Try again.',
                              ),
                            ),
                        },
                      )
                    }
                  >
                    Reopen
                  </Button>
                }
              >
                This topic is done
              </ChatNotice>
            )}
          </div>
        )}
        <ChatStage
          overlay={
            !(contentLoading && !handingOff) &&
            mode !== 'designer' &&
            !showLanding &&
            !firstPromptsAgent
          }
          body={
            contentLoading && !handingOff ? (
              <ChatLoading
                notice={
                  lookingForMain && mainUnreachable ? conversationUnreachableCopy(brand) : null
                }
              />
            ) : mode === 'designer' ? (
              <div className="tw:flex tw:min-h-0 tw:flex-1 tw:flex-col tw:overflow-y-auto">
                <DesignerLanding
                  proposes={proposeEdits}
                  composer={composer}
                  starters={
                    <StarterList
                      row={designerStarters}
                      loading={false}
                      failure={null}
                      disabled={readOnly || paused}
                      onPick={pickStarter}
                      onRetry={null}
                    />
                  }
                />
              </div>
            ) : showLanding ? (
              <PageTitledContext.Provider value={Boolean(chatId || embeddedIdentity)}>
                <div className="tw:flex tw:min-h-0 tw:flex-1 tw:flex-col tw:overflow-y-auto">
                  <ChatLanding
                    view={landing.view}
                    bare={discussing}
                    described={isTopic}
                    agentId={landingAgent && !landingAgent.is_default ? landingAgent.id : null}
                    picker={
                      !chatId && !agentConversations ? (
                        <AgentPicker
                          agents={agents.data ?? []}
                          sessions={sessions.data ?? []}
                          brand={brand}
                          selectedId={agentPick.id}
                          refused={agentPick.refused}
                          onPick={(choice) => pickAgent(choice.id, choice.key)}
                        />
                      ) : landingAgent && !landingAgent.is_default ? (
                        <RecordTitle className="chat-landing__agent tw:m-0 tw:text-xl tw:font-semibold tw:text-foreground">
                          {agent.label}
                        </RecordTitle>
                      ) : null
                    }
                    recent={chatId ? null : <RecentChats rows={sessions.data ?? []} />}
                    composer={composer}
                    starters={
                      subjectStarters ??
                      (discussing ? null : (
                        <StarterList
                          cards
                          row={landing.view.starters}
                          loading={landing.view.loading}
                          failure={
                            landing.view.failed ? "Couldn't load the suggested questions." : null
                          }
                          disabled={readOnly || paused}
                          onPick={pickStarter}
                          onRetry={landing.retry}
                        />
                      ))
                    }
                  />
                </div>
              </PageTitledContext.Provider>
            ) : firstPromptsAgent ? (
              <div className="tw:flex tw:min-h-0 tw:flex-1 tw:flex-col tw:overflow-y-auto">
                <AgentFirstPrompts
                  agentId={firstPromptsAgent.id}
                  isDefault={firstPromptsAgent.is_default === true}
                  title={firstPromptsAgent.greeting?.trim() || agent.label}
                  sub={firstPromptsAgent.role?.trim() || null}
                  row={landing.view.starters}
                  loading={landing.view.loading}
                  failure={landing.view.failed ? "Couldn't load the suggested questions." : null}
                  disabled={readOnly || paused}
                  onPick={pickStarter}
                  onRetry={landing.retry}
                />
              </div>
            ) : (
              <Transcript
                onSetupEngine={admin ? openEngineSetup : null}
                onContinueTopic={
                  canContinueTopic ? (turnId) => continueTopic.mutate(turnId) : undefined
                }
                onOpenContinuedSource={(continued) => onOpen(continued.sourceSessionId, true)}
                answerBubbles={embeddedAgent !== null}
                chatKey={chatId}
                state={handingOff && handoffState ? handoffState : shownState}
                waitingLabel={
                  startingComputer ? STARTING_COMPUTER_LABEL : clearing ? CLEARING_LABEL : null
                }
                identity={{
                  seed: agent.seed,
                  isDefault: agent.isDefault,
                  name: agent.label,
                }}
                viewer={viewer}
                topNotice={session.topNotice}
                revalidating={session.revalidating}
                hasOlder={session.hasOlder}
                onOlder={session.loadOlder}
                onRetry={(clientMsgId) => {
                  session.resend(clientMsgId)
                }}
                onDiscard={session.discard}
                onContinue={readOnly ? null : () => session.sendFromCard('continue')}
                pluginCheck={readOnly ? null : session.pluginCheck}
                onFeedback={feedback}
                onAskAgain={askAgain}
                onAskAgainMessage={readOnly ? null : session.askAgain}
                notes={{ client, chatId, agentId: agentId ?? null }}
                suggest={suggest}
                citations={{ onOpen: citationPane.open }}
                documentPreview={{
                  open: documentPane.open,
                  current: documentPane.id,
                }}
                paneErrored={appPreview.paneErrored}
                onOpenApp={appPreview.open}
                runCards={runCards.views}
                runCardApi={api}
                onRunDetails={openRunFacts}
                pinToHome={pinToHome ? pinHome : undefined}
                onBadAnswer={badAnswer}
                canFixAnswer={!readOnly && !paused}
                resultOnly={proposeEdits}
                artifactCards={{ artifacts: artifactsClient, origin: readerOrigin }}
                scheduleProposals={scheduleProposalsClient}
                settingsChanges={settingsChangesClient}
                conversationalAgents={conversationalAgentsClient}
                chatConnections={chatConnectionsClient}
                workflowRunCards={workflowRunCardClient}
                readPrivateDocumentQuery={client.privateDocumentQuery}
                packageAccess={packageAccessClient}
                fileChips={
                  chatId
                    ? { chatId, saves, onPreview: openPreview, delivered: files.delivered }
                    : null
                }
                decisionHandlers={decisionHandlers}
              />
            )
          }
        >
          {!chatId &&
            !memory.off &&
            userMemory?.on &&
            userMemory.agent_id &&
            userMemory.auto_noted.length > 0 && (
              <div className="chat-gutter tw:mx-auto tw:w-full tw:px-4 tw:pb-2" style={chatColumn}>
                <AutoNoted
                  notes={userMemory.auto_noted}
                  agentId={userMemory.agent_id}
                  client={client}
                />
              </div>
            )}
          {!showLanding && gap && gap.chatKey === chatId && (
            <div className="chat-gutter tw:mx-auto tw:w-full tw:px-4 tw:pb-2" style={chatColumn}>
              <GapResolverCard
                candidates={gap.candidates}
                seed={agent.seed}
                onAdd={(picks) => addFromGap(gap.question, gap.asked, picks)}
              />
            </div>
          )}
          {!showLanding && chatId && questionOffer && (
            <div className="chat-gutter tw:mx-auto tw:w-full tw:px-4 tw:pb-2" style={chatColumn}>
              <QuestionOfferCard
                offer={questionOffer}
                chatId={chatId}
                seed={agent.seed}
                client={client}
              />
            </div>
          )}
          {!showLanding && chatId && !questionOffer && shownDecisionOffer && (
            <div className="chat-gutter tw:mx-auto tw:w-full tw:px-4 tw:pb-2" style={chatColumn}>
              <DecisionOfferCard
                key={`${chatId}:${shownDecisionOffer.offer_id}`}
                offer={shownDecisionOffer}
                sentTo={decisionOffer?.sent_to ?? null}
                seed={agent.seed}
                client={decisionClient}
                onChange={(next) => {
                  if (next.offer) queryClient.setQueryData(decisionOfferKey(chatId), next)
                }}
                onHide={() => {
                  rememberDecisionOfferHidden(chatId, shownDecisionOffer.offer_id)
                  setHiddenOffer(`${chatId}:${shownDecisionOffer.offer_id}`)
                }}
              />
            </div>
          )}
          {!showLanding && nudge && (
            <div className="chat-gutter tw:mx-auto tw:w-full tw:px-4 tw:pb-2" style={chatColumn}>
              <NotifyOfferCard nudge={nudge} seed={agent.seed} client={lifecycle} />
            </div>
          )}
          {visibleLine && (
            <div className="chat-gutter tw:mx-auto tw:w-full tw:px-4 tw:pb-2" style={chatColumn}>
              <ChatNotice
                tone={visibleLine.tone}
                action={
                  visibleLine.action && !readOnly ? (
                    <Button variant="secondary" size="small" onClick={visibleLine.action.run}>
                      {visibleLine.action.label}
                    </Button>
                  ) : undefined
                }
              >
                {visibleLine.text}
              </ChatNotice>
            </div>
          )}
          {earlier && (
            <div className="chat-gutter tw:mx-auto tw:w-full tw:px-4 tw:pb-2" style={chatColumn}>
              <EarlierConversationBar
                onBack={
                  conversation.liveSessionId
                    ? () => onCreated(conversation.liveSessionId ?? '')
                    : null
                }
              />
            </div>
          )}
          <VoiceCallBar voice={voiceCall} />
          {!showLanding && adminChanges && session.state.outsideContent.tainted && (
            <div className="chat-gutter tw:mx-auto tw:w-full tw:px-4 tw:pb-2" style={chatColumn}>
              <OutsideContentBanner
                state={session.state.outsideContent}
                onClear={session.clearOutsideContent}
              />
            </div>
          )}
          {!showLanding && pendingDecisions.length > 0 && (
            <div
              className="chat-gutter tw:mx-auto tw:flex tw:min-h-0 tw:w-full tw:flex-col tw:px-4 tw:pb-2"
              style={chatColumn}
            >
              <ChatDock label="Waiting for your answer">
                {pendingDecisions.map((card) => (
                  <DecisionView key={card.requestId} card={card} handlers={decisionHandlers} />
                ))}
              </ChatDock>
            </div>
          )}
          {(contentLoading || !showLanding) && composer}
        </ChatStage>
        {preview && <FilePreviewDialog target={preview} onClose={() => setPreview(null)} />}
        {deletingTopic && (
          <ConfirmAction
            open
            title="Delete this topic?"
            body={`“${title}” and its messages are deleted for good. To keep them, mark the topic done instead.`}
            confirmLabel="Delete topic"
            cancelLabel="Cancel"
            tone="danger"
            busy={deleteTopic.isPending}
            error={deleteTopic.error ? deleteTopicError(deleteTopic.error) : undefined}
            onCancel={() => {
              deleteTopic.reset()
              setDeletingTopic(false)
            }}
            onConfirm={() => deleteTopic.mutate()}
          />
        )}
        {renaming && (
          <RenameTopicDialog
            open
            title={title}
            onRename={(next) =>
              patchTopic.mutate(
                { title: next },
                {
                  onError: (error) =>
                    toast.warning(
                      topicErrorMessage(error, 'The topic could not be renamed. Try again.'),
                    ),
                },
              )
            }
            onClose={() => setRenaming(false)}
          />
        )}
      </ChatLayout>
    </div>
  )
  return (
    <StopAskingContext.Provider value={approvalLevel.stopAsking}>
      <BubbleActionsProvider value={bubbles ?? (readOnly ? COPY_ONLY_BUBBLES : null)}>
        {page}
      </BubbleActionsProvider>
    </StopAskingContext.Provider>
  )
}
