"""SQLAlchemy models for Agnes's Postgres-backed app state.

Importing this package registers every model on ``src.db_pg.Base.metadata``;
Alembic's autogenerate reads that metadata to detect drift.

Add a new model by creating ``src/models/<name>.py`` that imports ``Base``
from ``src.db_pg`` and adds it to the ``__all__`` re-export below.
"""

from __future__ import annotations

from src.models.access_policy_revisions import AccessPolicyRevision
from src.models.account_email_changes import AccountEmailChange
from src.models.account_merges import AccountMerge
from src.models.admin_queue_notification_state import AdminQueueNotificationState
from src.models.agent_notify_outbox import AgentNotifyOutbox
from src.models.agent_credentials import AgentCredential
from src.models.sharing_rules import AgentExchangePolicy
from src.models.agent_execution_profiles import AgentExecutionProfile
from src.models.computers import Computer, ComputerAssignment, ComputerLogin, ComputerRecording
from src.models.render import ArtifactPreview, DataAppScreenshot, RenderEvidence, RenderJob
from src.models.agent_avatars import AgentAvatar
from src.models.agent_instruction_revisions import AgentInstructionRevision
from src.models.agent_pauses import AgentPause
from src.models.agent_run_shadows import AgentRunShadow
from src.models.agent_settings_versions import AgentPriorities, AgentSettingsVersion
from src.models.agent_settings_changes import AgentSettingsChange
from src.models.agent_questions import AgentContact, AgentQuestion, AgentQuestionHop
from src.models.cant_answer_reports import CantAnswerReport
from src.models.agent_tasks import AgentTask, AgentTaskRun
from src.models.agent_job_protocol import AgentJobBinding, AgentJobDelivery, AgentTurnOutcome
from src.models.copilot_background_runs import CopilotBackgroundRun
from src.models.agent_tool_approvals import AgentToolApproval
from src.models.agent_triggers import AgentTrigger, AgentTriggerDelivery
from src.models.agents import (
    Agent,
    AgentArtifact,
    AgentMemory,
    AgentRun,
    AgentSchedule,
    AgentScope,
    AgentScopeSnapshot,
    AgentWebhook,
    IdempotencyKey,
    LlmUsage,
)
from src.models.artifact_access_requests import ArtifactAccessRequest
from src.models.artifact_guests import (
    ArtifactGuest,
    ArtifactGuestChallenge,
    ArtifactGuestEpoch,
    ArtifactGuestInvite,
)
from src.models.artifact_ownership_transfers import ArtifactOwnershipTransfer
from src.models.artifact_prepared_numbers import ArtifactPreparedConsent, ArtifactPreparedResult
from src.models.artifact_reader_drafts import ArtifactReaderDraft
from src.models.artifact_response_receipts import ArtifactResponseReceipt
from src.models.artifact_thumbs import ArtifactThumb
from src.models.artifact_sheets import ArtifactSheetDraft, ArtifactSheetDraftChange
from src.models.artifacts import (
    Artifact,
    ArtifactBlobDeletion,
    ArtifactCommentMention,
    ArtifactCommentReply,
    ArtifactCommentThread,
    ArtifactCounter,
    ArtifactDataSnapshot,
    ArtifactDecision,
    ArtifactEditorAssistSpend,
    ArtifactEvent,
    ArtifactExpiryNotice,
    ArtifactFollow,
    ArtifactGrant,
    ArtifactLink,
    ArtifactLinkWords,
    ArtifactMetricUsage,
    ArtifactRead,
    ArtifactSearchIndex,
    ArtifactUsageEvent,
    ArtifactUsageTelemetryState,
    ArtifactUserGrant,
    ArtifactUserTag,
    ArtifactVersion,
    ArtifactWatch,
    ArtifactWatchChannel,
    ArtifactWebhook,
    ArtifactWorkingCopy,
    PersonalAgentSetting,
)
from src.models.audit import AuditLog
from src.models.knowledge_imports import (
    KnowledgeImport,
    KnowledgeImportArtifact,
    KnowledgeImportFlow,
    KnowledgeImportItem,
    KnowledgeImportPage,
    KnowledgeImportRun,
)
from src.models.chat import ChatMessage, ChatSession, UserWorkdir
from src.models.chat_admin_changes import ChatAdminChange, ChatOutsideContent, ChatOutsideValue
from src.models.chat_channels import (
    ChatChannel,
    ChatChannelArtifactGrant,
    ChatChannelContextBlock,
    ChatChannelContextPolicy,
    ChatChannelContribution,
    ChatChannelContributionGuardRail,
    ChatChannelContributionUse,
    ChatChannelGuardRail,
    ChatChannelGuardRailQuestion,
    ChatChannelInvitation,
    ChatChannelMember,
    ChatChannelMemberGuardRail,
    ChatChannelMemberRequest,
    ChatChannelMessage,
    ChatChannelReadMark,
    ChatChannelScopeItem,
    ChatChannelThread,
    ChatChannelToolCall,
    ChatChannelTurn,
)
from src.models.chat_broker_tickets import ChatBrokerTicket
from src.models.chat_card_facts import ChatCardFact
from src.models.chat_reactions import ChatMessageReaction
from src.models.chat_turn_outputs import ChatTurnOutput
from src.models.chat_turns import ChatOwner, ChatTurn
from src.models.chat_upload_conversions import ChatUploadConversion
from src.models.chat_uploads import ChatUpload
from src.models.client_sessions import (
    ClientIdentity,
    ClientSession,
    ClientSessionEvent,
    ClientSessionProjection,
    OtlpInboxRow,
    TelemetryBatch,
)
from src.models.collections import (
    CorpusChunk,
    CorpusFile,
    CorpusFileEvent,
    CorpusFileSource,
    DocumentReaderAccess,
    DocumentReaderFile,
    DocumentReaderWorkbook,
    DocumentSourceCollection,
    FileCorpus,
)
from src.models.company_decisions import CompanyDecision, DecisionOffer
from src.models.config import GlossaryTerm, InstanceTemplate, MetricDefinition, PersonalAccessToken
from src.models.connections import ConnectionSecret, SourceConnection
from src.models.agent_flags import AgentFlag
from src.models.data_app_collaborators import DataAppCollaborator
from src.models.data_app_ownership_offers import DataAppOwnershipOffer
from src.models.data_app_deployments import DataAppDeployment
from src.models.data_app_files import DataAppFile
from src.models.access_policy_writers import AccessPolicyWriter
from src.models.data_app_jobs import DataAppJob, DataAppJobRun
from src.models.data_app_tables import DataAppTable
from src.models.data_app_path_usage_days import DataAppPathUsageDay
from src.models.data_app_usage_days import DataAppUsageDay
from src.models.data_apps import DataApp
from src.models.knowledge_repositories import (
    KnowledgeRepository,
    KnowledgeRepositoryChunk,
    KnowledgeRepositoryFile,
    KnowledgeRepositoryLink,
)
from src.models.search_index import SearchDocument, SearchVector
from src.models.knowledge_repository_leases import KnowledgeRepositoryLease
from src.models.knowledge_repository_share_stops import KnowledgeRepositoryShareStop
from src.models.data_packages import DataPackage, DataPackageTable, DataPackageTool
from src.models.agent_action_policy import AgentActionTool
from src.models.agent_connection_sign_ins import AgentConnectionSignIn
from src.models.content_system_example_imports import ContentSystemExampleImport
from src.models.design_systems import DesignSystem, DesignSystemVersion
from src.models.export_watermarks import ExportWatermark
from src.models.extraction import ExtractionRun, ExtractionRunDay
from src.models.extraction_conditions import ExtractionCondition
from src.models.extraction_coverage import ExtractionCoverage
from src.models.graph_collection_stats import (
    EdgeCollectionMembership,
    NodeCollectionMembership,
    GraphCollectionStats,
    NodeCollectionTypeCounts,
)
from src.models.graph import Claim, Correction, Edge, Node, NodeAlias, NodeAliasFileSource, NodeAliasSource, IngestRun
from src.models.graph_merge import (
    GraphKeepApart,
    GraphMergeLog,
    GraphMergeRetainedClaim,
    NodeMatchKey,
    NodeMatchKeySource,
)
from src.models.facts_llm_cache import FactsLlmCache
from src.models.fast_path_decisions import FastPathDecision
from src.models.google_chat import GoogleChatBinding
from src.models.google_group_sync_state import GoogleGroupSyncState
from src.models.directory import (
    DirectoryAbsence,
    DirectoryAdminEdit,
    DirectoryChange,
    UnitGroup,
    DirectoryIdentity,
    DirectoryImport,
    DirectoryPerson,
    DirectoryScimResource,
    DirectorySourceRow,
    DirectorySyncRow,
    OrgSource,
    UserOrgAttributes,
)
from src.models.people import DirectoryCorrection, HelpRecord, JobDescription
from src.models.people import AgentResponsibility, AgentUnit, Capability, CapabilityEvidence, CapabilityEvidenceAsk
from src.models.source_access import (
    BigQueryEnforcementEpoch,
    MaterializedResultBases,
    SourceOAuthFlow,
    SourceUserCredential,
)
from src.models.group_sync_state import GroupSyncState
from src.models.home_layouts import HomeLayout
from src.models.data_package_quality_reports import DataPackageQualityReport
from src.models.brain_testing import BrainTestData, BrainTestHeld
from src.models.brain_pages import (
    BrainArea,
    BrainAssignment,
    BrainCommentLink,
    BrainPageState,
    BrainRestructure,
    BrainTopic,
)
from src.models.home_pins import HomePin
from src.models.nav_pins import NavPin
from src.models.app_menu_sections import AppMenuSection
from src.models.monitoring import (
    MonitoringDeliveryReceipt,
    MonitoringEvaluation,
    MonitoringEvaluationRequest,
    MonitoringFinding,
    MonitoringFindingState,
    MonitoringIndicator,
    MonitoringSelection,
    MonitoringSet,
)
from src.models.issue_connectors import (
    IssueConnector,
    IssueConnectorEvent,
    IssueConnectorFeedState,
    IssueConnectorLink,
    IssueConnectorMessage,
    IssueConnectorPerson,
)
from src.models.issue_reports import IssueComment, IssueCommentAttachment, IssueReport
from src.models.support_pull_state import SupportPullState
from src.models.service_problem_posts import ServiceProblemPost
from src.models.issue_triage import (
    IssueAnswerHold,
    IssueReleasedKey,
    IssueResponderMove,
    IssueTriage,
    IssueTriageRubric,
)
from src.models.jobs import Job
from src.models.knowledge import (
    MemoryDomain,
    MemoryDomainSuggestion,
)
from src.models.knowledge_digests import KnowledgeDigest
from src.models.llm_observability import ChatMessageFeedback, LlmCall, LlmCallIntent
from src.models.lookup import (
    BqMetadataCache,
    ColumnMetadata,
    UserSyncSettings,
    ViewOwnership,
)
from src.models.mcp import (
    MCPOAuthFlow,
    MCPSecret,
    MCPSource,
    MCPSourceOAuthClient,
    MCPUserOAuthToken,
    MCPUserSecret,
    SetupToken,
    ToolGrant,
    ToolRegistry,
)
from src.models.improvement_proposals import ImprovementProposal, ImprovementProposalEvidence
from src.models.mcp_source_instructions import MCPSourceInstructions
from src.models.mcp_source_member_access import MCPSourceMemberAccess
from src.models.mcp_source_status import MCPSourceStatus
from src.models.brain_score import (
    BrainScoreAttempt,
    BrainScoreExpectation,
    BrainScoreExpectationHistory,
    BrainScoreStory,
    BrainScoreStoryResult,
    BrainScoreStoryStep,
    BrainScorePersona,
    BrainScoreQuestion,
    BrainScoreRun,
    BrainScoreSet,
)
from src.models.memory_checks import MemoryCheck, MemoryCheckAttempt, MemoryCheckEvaluation, MemoryCheckRun
from src.models.memory_detection_runs import MemoryDetectionRun
from src.models.memory_items import (
    MemoryItem,
    MemoryItemDismissal,
    MemoryItemDomain,
    MemoryItemRevision,
    MemoryItemUsage,
)
from src.models.memory_signals import (
    MemoryOpenQuestion,
    MemoryOpenQuestionGroup,
    MemoryQuestionAsk,
    MemorySignal,
    MemorySignalCapture,
    MemorySignalPlacement,
)
from src.models.misc import (
    NewsTemplate,
    PendingCode,
    ScriptRegistry,
    TableProfile,
    TelegramLink,
)
from src.models.certified_queries import (
    ArtifactCertifiedLock,
    ArtifactCertifiedQueryUsage,
    CertifiedQuery,
    CertifiedQueryCertification,
    CertifiedQueryCheck,
    CertifiedQueryRecertificationNotice,
)
from src.models.metric_approvals import MetricApproval, MetricExecutionPolicy, MetricOwner, MetricReferenceLink
from src.models.notifications import Notification, NotificationInboxSeen
from src.models.oauth import OAuthAccessToken, OAuthAuthCode, OAuthClient, OAuthRefreshToken
from src.models.ontology_drafts import OntologyDraft
from src.models.ops import SyncHistory, SyncState, TableRegistry
from src.models.personal_agent import (
    PersonalAgent,
    PersonalAgentBatch,
    PersonalAgentDigest,
    PersonalAgentDigestItem,
    PersonalAgentDisposition,
    PersonalAgentIntent,
    PersonalAgentMissedReport,
    PersonalAgentNote,
    PersonalAgentNotice,
    PersonalAgentOutbox,
    PersonalAgentRule,
    PersonalAgentSpend,
)
from src.models.ops_export import OpsExportState
from src.models.instance_mirror import (
    InstanceMirrorCursor,
    InstanceMirrorPerson,
    InstanceMirrorRun,
    InstanceMirrorSample,
)
from src.models.otlp_ledger import OtlpLockWaitMinute, OtlpOutcomeMinute, OtlpRejectedTokenMinute
from src.models.worker_load import WorkerLoadMinute, WorkerRouteMinute
from src.models.product_events import McpClientName, ProductEvent, ProductEventsState
from src.models.push import PushDelivery, PushDevice
from src.models.process_restart import ProcessRestartRequest
from src.models.standing_instructions import StandingInstruction, StandingInstructionRevision
from src.models.rbac import (
    ResourceGrant,
    User,
    UserGroup,
    UserGroupMember,
)
from src.models.recipes import Recipe
from src.models.semantic import DataPackageSemanticModel, SemanticModel, SemanticSource
from src.models.semantic_annotations import SemanticAnnotation
from src.models.semantic_coverage import ResourceSourceTag
from src.models.semantic_dataset_links import SemanticDatasetLink
from src.models.semantic_feedback import SemanticFeedback, SemanticFeedbackOccurrence, SemanticFeedbackVote
from src.models.semantic_health_mutes import SemanticHealthMute
from src.models.session_annotations import SessionAnnotation
from src.models.session_facets import SessionFacet
from src.models.session_classification import (
    SessionClassification,
    SessionClassificationHistory,
    SessionSensitivityState,
)
from src.models.session_classification_chunk import SessionClassificationChunk
from src.models.session_sensitivity_answer import SessionSensitivityAnswer
from src.models.session_failure_issues import SessionFailureIssue, SessionFailureIssueConversation
from src.models.session_analysis_snapshots import SessionAnalysisSnapshot
from src.models.session_saved_views import SessionSavedView
from src.models.session_taxonomy import SessionTaxonomyEvent, SessionTaxonomyNode
from src.models.session_topic_findings import SessionTopicFinding
from src.models.session_topics import (
    SessionFacetEmbedding,
    SessionTopic,
    SessionTopicAssignment,
    SessionTopicRun,
)
from src.models.share_requests import ShareRequest
from src.models.connection_access_requests import ConnectionAccessRequest
from src.models.package_access_requests import PackageAccessRequest
from src.models.embedding_serving import (
    CorpusChunkReuse,
    CorpusChunkVector,
    EmbeddingFill,
    EmbeddingServing,
    KnowledgeRepositoryChunkVector,
)
from src.models.sharepoint_access import SpContentDependency
from src.models.sharepoint_state import (
    SharepointConnectionState,
    SharepointCrawlItem,
    SharepointFactsDoc,
    SharepointLabelObservation,
)
from src.models.sso import SsoConfig, UserExternalIdentity
from src.models.store import (
    MarketplacePlugin,
    MarketplacePluginHistory,
    MarketplacePluginVersionEvent,
    MarketplaceRegistry,
    StoreEntity,
    StoreEntityVote,
    StoreLintDismissal,
    StoreLintEntityState,
    StoreLintFinding,
    StoreLintRun,
    StoreSubmission,
    UserPluginOptout,
    UserStackSubscription,
    UserStoreInstall,
)
from src.models.telemetry import (
    SessionProcessorState,
    UsageEvent,
    UsageMarketplaceItemDaily,
    UsageMarketplaceItemWindow,
    UsageSessionSummary,
    UsageToolDaily,
    UsageTurn,
    UserObservabilityView,
)
from src.models.teams import TeamsBindingCode, TeamsIdentity, TeamsThread
from src.models.user_agent_listings import UserAgentListing
from src.models.user_journey import UserJourneyState
from src.models.user_memory_settings import UserMemorySetting
from src.models.user_preferences import UserAgentAdminTools, UserAgentApprovalLevel, UserPreference
from src.models.daily_budget_topups import DailyBudgetTopup
from src.models.voice import (
    AgentInstructionArtifact,
    AgentVoiceExtension,
    AgentVoiceSettings,
    PhoneEnrolmentChallenge,
    UserPhoneNumber,
    UserPhonePin,
    VoiceCall,
    VoiceCallTranscriptChunk,
    VoiceDtmfFailure,
)
from src.models.vault import SystemSecret
from src.models.voice_outbound import VoiceOutboundCall
from src.models.wallet import (
    Merchant,
    SpendingMandate,
    Wallet,
    WalletAllowance,
    WalletChainEvent,
    WalletJournalEntry,
    WalletNotice,
    WalletPurchase,
)
from src.models.wallet_access import AccessCredential, AccessUsage, PurchasedAccess, PurchasedAccessGroup
from src.models.web_journeys import WebEvent, WebJourneySample
from src.models.workflows import (
    Workflow,
    WorkflowActivation,
    WorkflowApproval,
    WorkflowAttempt,
    WorkflowBudgetReservation,
    WorkflowConsent,
    WorkflowCursor,
    WorkflowDeputy,
    WorkflowDeputyEvent,
    WorkflowEventKey,
    WorkflowEventOutbox,
    WorkflowEventRevision,
    WorkflowEventWebhook,
    WorkflowInvocation,
    WorkflowReceipt,
    WorkflowReceiptEvent,
    WorkflowRun,
    WorkflowRunEventSequence,
    WorkflowRunInput,
    WorkflowStepRun,
    WorkflowTrigger,
    WorkflowTriggerDelivery,
    WorkflowVersion,
)
from src.models.ui_preview_feedback import UiPreviewFeedback

__all__ = [
    "BrainTestData",
    "BrainTestHeld",
    "AccessPolicyWriter",
    "AgentActionTool",
    "AgentConnectionSignIn",
    "AgentSettingsChange",
    "GraphMergeLog",
    "GraphMergeRetainedClaim",
    "GraphKeepApart",
    "NodeMatchKey",
    "NodeMatchKeySource",
    "Workflow",
    "WorkflowActivation",
    "WorkflowApproval",
    "WorkflowAttempt",
    "WorkflowBudgetReservation",
    "WorkflowConsent",
    "WorkflowCursor",
    "WorkflowDeputy",
    "WorkflowDeputyEvent",
    "WorkflowEventKey",
    "WorkflowEventOutbox",
    "WorkflowEventRevision",
    "WorkflowEventWebhook",
    "WorkflowInvocation",
    "WorkflowReceipt",
    "WorkflowReceiptEvent",
    "WorkflowRun",
    "WorkflowRunEventSequence",
    "WorkflowRunInput",
    "WorkflowStepRun",
    "WorkflowTrigger",
    "WorkflowTriggerDelivery",
    "WorkflowVersion",
    "AgentInstructionRevision",
    "AccessCredential",
    "AccessUsage",
    "PurchasedAccess",
    "PurchasedAccessGroup",
    "Merchant",
    "SpendingMandate",
    "Wallet",
    "WalletAllowance",
    "WalletChainEvent",
    "WalletJournalEntry",
    "WalletNotice",
    "WalletPurchase",
    "AccessPolicyRevision",
    "AccountEmailChange",
    "AccountMerge",
    "Agent",
    "AgentArtifact",
    "AgentCredential",
    "AgentExchangePolicy",
    "AgentExecutionProfile",
    "Computer",
    "ComputerAssignment",
    "ComputerLogin",
    "ComputerRecording",
    "ArtifactPreview",
    "DataAppScreenshot",
    "RenderEvidence",
    "RenderJob",
    "AgentContact",
    "AgentAvatar",
    "AgentPause",
    "AgentRunShadow",
    "AgentPriorities",
    "AgentSettingsVersion",
    "AgentQuestion",
    "AgentQuestionHop",
    "CantAnswerReport",
    "AgentTask",
    "AgentTaskRun",
    "AgentJobBinding",
    "CopilotBackgroundRun",
    "AgentJobDelivery",
    "AgentTurnOutcome",
    "AgentMemory",
    "AgentRun",
    "AgentSchedule",
    "AgentScope",
    "AgentScopeSnapshot",
    "AgentToolApproval",
    "AgentTrigger",
    "AgentTriggerDelivery",
    "AgentWebhook",
    "Artifact",
    "ArtifactBlobDeletion",
    "ArtifactLinkWords",
    "ArtifactAccessRequest",
    "ArtifactGuest",
    "ArtifactGuestChallenge",
    "ArtifactGuestEpoch",
    "ArtifactGuestInvite",
    "ArtifactOwnershipTransfer",
    "ArtifactCommentMention",
    "ArtifactCommentReply",
    "ArtifactCommentThread",
    "ArtifactCounter",
    "ArtifactDataSnapshot",
    "ArtifactMetricUsage",
    "ArtifactDecision",
    "ArtifactEditorAssistSpend",
    "ArtifactExpiryNotice",
    "ArtifactGrant",
    "ArtifactLink",
    "ArtifactRead",
    "ArtifactSearchIndex",
    "ArtifactUsageEvent",
    "ArtifactUsageTelemetryState",
    "ArtifactUserGrant",
    "ArtifactUserTag",
    "ArtifactVersion",
    "ArtifactWorkingCopy",
    "ArtifactReaderDraft",
    "ArtifactResponseReceipt",
    "ArtifactPreparedConsent",
    "ArtifactPreparedResult",
    "ArtifactThumb",
    "ArtifactSheetDraft",
    "ArtifactSheetDraftChange",
    "KnowledgeImport",
    "KnowledgeImportFlow",
    "KnowledgeImportItem",
    "KnowledgeImportArtifact",
    "KnowledgeImportRun",
    "KnowledgeImportPage",
    "ArtifactWatch",
    "ArtifactWatchChannel",
    "ArtifactWebhook",
    "ArtifactEvent",
    "ArtifactFollow",
    "PersonalAgentSetting",
    "AuditLog",
    "BqMetadataCache",
    "ChatAdminChange",
    "ChatBrokerTicket",
    "ChatMessage",
    "ChatMessageFeedback",
    "ChatMessageReaction",
    "ChatOutsideContent",
    "ChatOutsideValue",
    "ChatSession",
    "ChatOwner",
    "ChatTurn",
    "ChatChannel",
    "ChatChannelArtifactGrant",
    "ChatChannelContextBlock",
    "ChatChannelContextPolicy",
    "ChatChannelContribution",
    "ChatChannelContributionGuardRail",
    "ChatChannelContributionUse",
    "ChatChannelGuardRail",
    "ChatChannelGuardRailQuestion",
    "ChatChannelInvitation",
    "ChatChannelMember",
    "ChatChannelMemberGuardRail",
    "ChatChannelMemberRequest",
    "ChatChannelMessage",
    "ChatChannelReadMark",
    "ChatChannelScopeItem",
    "ChatChannelThread",
    "ChatChannelToolCall",
    "ChatChannelTurn",
    "ChatTurnOutput",
    "ChatUpload",
    "ChatUploadConversion",
    "Claim",
    "ClientIdentity",
    "ClientSession",
    "ClientSessionEvent",
    "ClientSessionProjection",
    "ColumnMetadata",
    "CompanyDecision",
    "DecisionOffer",
    "ConnectionSecret",
    "CorpusChunk",
    "CorpusFile",
    "CorpusFileEvent",
    "CorpusFileSource",
    "DocumentReaderAccess",
    "DocumentReaderFile",
    "DocumentReaderWorkbook",
    "DocumentSourceCollection",
    "Correction",
    "DataApp",
    "AgentFlag",
    "DataAppCollaborator",
    "DataAppOwnershipOffer",
    "KnowledgeRepository",
    "KnowledgeRepositoryChunk",
    "KnowledgeRepositoryFile",
    "KnowledgeRepositoryLink",
    "KnowledgeRepositoryLease",
    "SearchDocument",
    "SearchVector",
    "KnowledgeRepositoryShareStop",
    "DataAppDeployment",
    "DataAppFile",
    "DataAppJob",
    "DataAppJobRun",
    "DataAppTable",
    "DataAppPathUsageDay",
    "DataAppUsageDay",
    "DataPackage",
    "DataPackageSemanticModel",
    "DataPackageTable",
    "DataPackageTool",
    "ContentSystemExampleImport",
    "DesignSystem",
    "DesignSystemVersion",
    "Edge",
    "EdgeCollectionMembership",
    "ExportWatermark",
    "ExtractionCondition",
    "ExtractionCoverage",
    "ExtractionRun",
    "ExtractionRunDay",
    "Node",
    "NodeAlias",
    "NodeAliasFileSource",
    "NodeAliasSource",
    "NodeCollectionMembership",
    "GraphCollectionStats",
    "NodeCollectionTypeCounts",
    "FactsLlmCache",
    "FileCorpus",
    "GlossaryTerm",
    "GoogleGroupSyncState",
    "OrgSource",
    "DirectoryAbsence",
    "DirectoryAdminEdit",
    "DirectoryChange",
    "UnitGroup",
    "DirectoryIdentity",
    "DirectoryImport",
    "DirectoryPerson",
    "DirectoryScimResource",
    "DirectorySourceRow",
    "DirectorySyncRow",
    "OtlpInboxRow",
    "UserOrgAttributes",
    "BigQueryEnforcementEpoch",
    "MaterializedResultBases",
    "SourceOAuthFlow",
    "SourceUserCredential",
    "GroupSyncState",
    "IdempotencyKey",
    "ImprovementProposal",
    "ImprovementProposalEvidence",
    "IngestRun",
    "InstanceTemplate",
    "IssueComment",
    "IssueCommentAttachment",
    "HomeLayout",
    "DataPackageQualityReport",
    "BrainArea",
    "BrainAssignment",
    "BrainCommentLink",
    "BrainPageState",
    "BrainRestructure",
    "BrainTopic",
    "HomePin",
    "NavPin",
    "AppMenuSection",
    "MonitoringDeliveryReceipt",
    "MonitoringEvaluation",
    "MonitoringEvaluationRequest",
    "MonitoringFinding",
    "MonitoringFindingState",
    "MonitoringIndicator",
    "MonitoringSelection",
    "MonitoringSet",
    "IssueReport",
    "IssueConnector",
    "IssueConnectorEvent",
    "IssueConnectorFeedState",
    "IssueConnectorLink",
    "IssueConnectorMessage",
    "IssueConnectorPerson",
    "SupportPullState",
    "ServiceProblemPost",
    "IssueReleasedKey",
    "IssueResponderMove",
    "IssueTriage",
    "IssueAnswerHold",
    "IssueTriageRubric",
    "Job",
    "KnowledgeDigest",
    "LlmCall",
    "LlmCallIntent",
    "LlmUsage",
    "MCPOAuthFlow",
    "MCPSecret",
    "MCPSource",
    "MCPSourceMemberAccess",
    "MCPSourceInstructions",
    "MCPSourceStatus",
    "MCPSourceOAuthClient",
    "MCPUserOAuthToken",
    "MCPUserSecret",
    "MarketplacePlugin",
    "MarketplacePluginHistory",
    "MarketplacePluginVersionEvent",
    "MarketplaceRegistry",
    "BrainScoreAttempt",
    "BrainScoreExpectation",
    "BrainScoreExpectationHistory",
    "BrainScoreStory",
    "BrainScoreStoryResult",
    "BrainScoreStoryStep",
    "BrainScorePersona",
    "BrainScoreQuestion",
    "BrainScoreRun",
    "BrainScoreSet",
    "MemoryCheck",
    "MemoryCheckAttempt",
    "MemoryCheckEvaluation",
    "MemoryCheckRun",
    "MemoryDetectionRun",
    "MemoryDomain",
    "MemoryDomainSuggestion",
    "MemoryItem",
    "MemoryItemDismissal",
    "MemoryItemDomain",
    "MemoryItemRevision",
    "MemoryItemUsage",
    "MemoryOpenQuestion",
    "MemoryOpenQuestionGroup",
    "MemoryQuestionAsk",
    "MemorySignal",
    "MemorySignalCapture",
    "MemorySignalPlacement",
    "MetricDefinition",
    "NewsTemplate",
    "Notification",
    "NotificationInboxSeen",
    "AdminQueueNotificationState",
    "AgentNotifyOutbox",
    "OAuthAccessToken",
    "OAuthAuthCode",
    "OAuthClient",
    "OAuthRefreshToken",
    "OntologyDraft",
    "PendingCode",
    "PersonalAgent",
    "PersonalAgentBatch",
    "PersonalAgentDigest",
    "PersonalAgentDigestItem",
    "PersonalAgentDisposition",
    "PersonalAgentIntent",
    "PersonalAgentMissedReport",
    "PersonalAgentNote",
    "PersonalAgentNotice",
    "PersonalAgentOutbox",
    "PersonalAgentRule",
    "StandingInstruction",
    "StandingInstructionRevision",
    "PersonalAgentSpend",
    "PersonalAccessToken",
    "ProcessRestartRequest",
    "Recipe",
    "ResourceGrant",
    "ResourceSourceTag",
    "ScriptRegistry",
    "SemanticAnnotation",
    "SemanticDatasetLink",
    "SemanticFeedback",
    "SemanticFeedbackOccurrence",
    "SemanticFeedbackVote",
    "ArtifactCertifiedLock",
    "ArtifactCertifiedQueryUsage",
    "CertifiedQuery",
    "CertifiedQueryCertification",
    "CertifiedQueryCheck",
    "CertifiedQueryRecertificationNotice",
    "MetricApproval",
    "MetricExecutionPolicy",
    "MetricOwner",
    "MetricReferenceLink",
    "SemanticHealthMute",
    "SemanticModel",
    "SemanticSource",
    "SessionAnnotation",
    "SessionFacet",
    "SessionClassification",
    "SessionClassificationChunk",
    "SessionSensitivityAnswer",
    "SessionClassificationHistory",
    "SessionSensitivityState",
    "SessionFailureIssue",
    "SessionFailureIssueConversation",
    "SessionFacetEmbedding",
    "SessionProcessorState",
    "SessionAnalysisSnapshot",
    "SessionSavedView",
    "UiPreviewFeedback",
    "SessionTaxonomyEvent",
    "SessionTaxonomyNode",
    "SessionTopicFinding",
    "SessionTopic",
    "SessionTopicAssignment",
    "SessionTopicRun",
    "SetupToken",
    "ShareRequest",
    "ConnectionAccessRequest",
    "PackageAccessRequest",
    "CorpusChunkReuse",
    "CorpusChunkVector",
    "EmbeddingFill",
    "EmbeddingServing",
    "KnowledgeRepositoryChunkVector",
    "SharepointConnectionState",
    "SharepointCrawlItem",
    "SharepointFactsDoc",
    "SharepointLabelObservation",
    "SpContentDependency",
    "SourceConnection",
    "SsoConfig",
    "StoreEntity",
    "StoreEntityVote",
    "StoreLintDismissal",
    "StoreLintEntityState",
    "StoreLintFinding",
    "StoreLintRun",
    "StoreSubmission",
    "SyncHistory",
    "SyncState",
    "SystemSecret",
    "TableProfile",
    "TableRegistry",
    "TelegramLink",
    "TelemetryBatch",
    "ToolGrant",
    "ToolRegistry",
    "UsageEvent",
    "UsageMarketplaceItemDaily",
    "UsageMarketplaceItemWindow",
    "UsageSessionSummary",
    "UsageToolDaily",
    "UsageTurn",
    "User",
    "UserExternalIdentity",
    "UserMemorySetting",
    "UserGroup",
    "UserGroupMember",
    "UserJourneyState",
    "UserObservabilityView",
    "UserPluginOptout",
    "UserStackSubscription",
    "UserStoreInstall",
    "UserSyncSettings",
    "UserWorkdir",
    "ViewOwnership",
    "WebEvent",
    "WebJourneySample",
    "McpClientName",
    "ProductEvent",
    "OpsExportState",
    "InstanceMirrorCursor",
    "InstanceMirrorPerson",
    "InstanceMirrorRun",
    "InstanceMirrorSample",
    "OtlpLockWaitMinute",
    "OtlpOutcomeMinute",
    "OtlpRejectedTokenMinute",
    "WorkerLoadMinute",
    "WorkerRouteMinute",
    "ProductEventsState",
    "ChatCardFact",
    "FastPathDecision",
    "PushDelivery",
    "PushDevice",
    "AgentInstructionArtifact",
    "AgentVoiceSettings",
    "PhoneEnrolmentChallenge",
    "UserPhoneNumber",
    "UserAgentAdminTools",
    "UserAgentApprovalLevel",
    "UserAgentListing",
    "UserPreference",
    "DailyBudgetTopup",
    "VoiceCall",
    "VoiceCallTranscriptChunk",
    "AgentVoiceExtension",
    "UserPhonePin",
    "VoiceDtmfFailure",
    "VoiceOutboundCall",
    "TeamsIdentity",
    "GoogleChatBinding",
    "TeamsBindingCode",
    "TeamsThread",
    "JobDescription",
    "HelpRecord",
    "DirectoryCorrection",
    "AgentResponsibility",
    "AgentUnit",
    "Capability",
    "CapabilityEvidence",
    "CapabilityEvidenceAsk",
]
