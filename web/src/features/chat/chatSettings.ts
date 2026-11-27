import type { Bootstrap } from '../../bootstrap'
import type { ChatPageProps } from './ChatPage'

export type ChatSettings = Pick<
  ChatPageProps,
  | 'brand'
  | 'viewer'
  | 'agentProfiles'
  | 'agentConversations'
  | 'conversationPrewarm'
  | 'backgroundRuns'
  | 'readerOrigin'
  | 'publicLinks'
  | 'journeyMetrics'
  | 'admin'
  | 'userMemory'
  | 'mediaUpload'
  | 'messageMaxChars'
  | 'pinToHome'
  | 'sendWhileAnswering'
  | 'voice'
  | 'agentPanel'
  | 'agentFirstPrompts'
  | 'agentChatSetup'
  | 'agentOpensReady'
  | 'handoffChains'
  | 'quickChoices'
  | 'questionOffers'
  | 'adminChanges'
  | 'decisionOffers'
>

export const chatSettings = (bootstrap: Bootstrap): ChatSettings => {
  const { user, instance } = bootstrap
  const agentProfiles = bootstrap.flags?.guards.agent_profiles !== false
  return {
    brand: instance.brand_short ?? instance.brand,
    viewer: { name: user.name ?? undefined, email: user.email ?? undefined },
    agentProfiles,
    agentConversations: bootstrap.agent_conversations === true && agentProfiles,
    conversationPrewarm: bootstrap.switches?.copilot_conversation_prewarm === true,
    backgroundRuns: bootstrap.switches?.copilot_conversation_background_runs === true,
    readerOrigin: bootstrap.artifacts?.origin ?? '',
    publicLinks: bootstrap.artifacts?.public_links ?? true,
    journeyMetrics: bootstrap.web_journey_metrics === true,
    admin: user.is_admin,
    userMemory: bootstrap.user_memory,
    mediaUpload: bootstrap.chat_media_upload,
    messageMaxChars: bootstrap.chat_message_max_chars,
    pinToHome: bootstrap.chat_pin_to_home === true,
    sendWhileAnswering: bootstrap.chat_merge_follow_ups === true,
    voice: bootstrap.voice,
    agentPanel: bootstrap.flags?.guards.agent_panel === true,
    agentFirstPrompts: bootstrap.switches?.agent_first_prompts === true,
    agentChatSetup: bootstrap.switches?.agent_chat_setup === true,
    agentOpensReady: bootstrap.switches?.agent_opens_ready === true,
    handoffChains: bootstrap.flags?.guards.agent_handoff_chains === true,
    quickChoices: bootstrap.chat_quick_choices === true,
    questionOffers: bootstrap.chat_question_offers === true,
    adminChanges: bootstrap.flags?.guards.chat_admin_writes === true,
    decisionOffers: bootstrap.chat_decision_offers === true,
  }
}
