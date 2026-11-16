import type { SettingItem, SettingOption, SettingValue } from '../../../patterns/settingsParts'
import type { OverviewResponse } from '../api'
import { modelName } from '../copy'

export type ChatModels = NonNullable<OverviewResponse['ai_chat']>
type ChatOption = ChatModels['options'][number]
type LastChatModel = OverviewResponse['chat_model']

export const CHAT_MODELS_GROUP = 'Chat models'
export const CHAT_MODEL_NOTE = 'chat.model'

const CONVERSATION = 'chat.copilot.conversation.model'
const WORK = 'chat.copilot.work.model'
const CHOICE = 'chat.copilot.choice.models'
const TIERS = ['light', 'standard', 'heavy'] as const
const tierModel = (tier: string) => `chat.copilot.routing.${tier}.model`
const tierEffort = (tier: string) => `chat.copilot.routing.${tier}.reasoning_effort`

interface Placement {
  label: string
  help: string
  essential?: number
}

const TIER_NAME: Record<(typeof TIERS)[number], string> = {
  light: 'simple messages',
  standard: 'harder work',
  heavy: 'hardest work',
}

const TIER_HELP: Record<(typeof TIERS)[number], string> = {
  light: 'The model Automatic starts each message on.',
  standard: 'The model Automatic moves to for harder work.',
  heavy: 'The model Automatic moves to for the hardest work.',
}

const EFFORT_HELP =
  'How much the model thinks before it answers: low is the fastest and cheapest, max the most thorough.'

export const CHAT_SETTINGS: Record<string, Placement> = {
  [CONVERSATION]: {
    label: 'Model for chat',
    help: 'The model chat answers with. Automatic lets Agnes pick the light, standard or heavy tier for each message. Pick a model from another provider to run every conversation on that one model. An agent set to its own model keeps it.',
    essential: 6.5,
  },
  [WORK]: {
    label: 'Model for agent runs',
    help: 'The model for agent runs started through the API and for work one agent hands to another. Automatic works as it does for chat. An agent set to its own model keeps it.',
  },
  ...Object.fromEntries(
    TIERS.map((tier) => [
      tierModel(tier),
      { label: `Automatic: ${TIER_NAME[tier]}`, help: TIER_HELP[tier] },
    ]),
  ),
  'features.copilot_model_choice': {
    label: 'Model choice in chat',
    help: 'Lets people pick a model for a conversation from “Models people can choose”. An agent set to its own model keeps it. Off by default.',
  },
  [CHOICE]: {
    label: 'Models people can choose',
    help: 'The models a person can pick for a conversation, next to Automatic. With none ticked, people get no choice.',
  },
  'features.copilot_model_providers': {
    label: 'Chat on models from other providers',
    help: 'Lets chat run on models from your other providers: as the model for chat, as a tier model and as a model people can choose. Needs “Route AI calls by task” on. Off by default.',
  },
  'chat.copilot.conversation.reasoning_effort': {
    label: 'Reasoning effort: chat',
    help: `${EFFORT_HELP} Applies to Claude models. For a model from another provider, set it on that provider.`,
  },
  'chat.copilot.work.reasoning_effort': {
    label: 'Reasoning effort: agent runs',
    help: `${EFFORT_HELP} Applies to Claude models. For a model from another provider, set it on that provider.`,
  },
  ...Object.fromEntries(
    TIERS.map((tier) => [
      tierEffort(tier),
      {
        label: `Reasoning effort: ${TIER_NAME[tier]}`,
        help: EFFORT_HELP,
      },
    ]),
  ),
}

const ORDER = Object.keys(CHAT_SETTINGS)

export const isChatSetting = (key: string): boolean => key in CHAT_SETTINGS

export function placeChatSetting(item: SettingItem): SettingItem {
  const place = CHAT_SETTINGS[item.key]
  if (!place) return item
  return {
    ...item,
    area: 'ai',
    group: CHAT_MODELS_GROUP,
    label: place.label,
    help: place.help,
    essential: place.essential ?? null,
  }
}

const AUTOMATIC = 'Automatic'
const AUTOMATIC_HELP = 'Agnes picks the light, standard or heavy tier as the work needs.'
const NOT_SERVED = 'No provider serves this model to chat now. Pick another.'
const EFFORTS = ['low', 'medium', 'high', 'max'] as const
const OTHER_PROVIDER_EFFORTS = 'Max is only for Claude models.'

function optionOf(o: ChatOption): SettingOption {
  return {
    value: o.id,
    label: o.claude ? modelName(o.id) : o.id,
    description: o.claude ? `Claude, through ${o.provider_label}` : `From ${o.provider_label}`,
    unavailable: o.unavailable ?? undefined,
  }
}

const savedOption = (id: string): SettingOption => ({
  value: id,
  label: id,
  unavailable: NOT_SERVED,
})

const textOf = (v: SettingValue): string => (typeof v === 'string' ? v.trim() : '')

function shown(item: SettingItem): string {
  return textOf(item.value) || textOf(item.defaultValue)
}

const compact = (item: SettingItem): SettingItem => ({
  ...item,
  kind: 'select',
  control: undefined,
  pickOnly: undefined,
})

function fixedModel(item: SettingItem, chat: ChatModels): SettingItem {
  const options = chat.options
  const claude = options.filter((o) => o.claude).map((o) => o.id)
  const current = shown(item)
  const automatic = claude.includes(current) ? current : textOf(item.defaultValue)
  const named = options.filter((o) => !o.claude)
  const known = current === automatic || named.some((o) => o.id === current)
  return {
    ...item,
    kind: 'text',
    control: 'model',
    pickOnly: true,
    value: current || null,
    options: [
      {
        value: automatic,
        label: AUTOMATIC,
        description: AUTOMATIC_HELP,
        unavailable: chat.automatic_unavailable ?? undefined,
      },
      ...named.map(optionOf),
      ...(current && !known ? [savedOption(current)] : []),
    ],
  }
}

function tierModelItem(item: SettingItem, options: ChatOption[]): SettingItem {
  const current = shown(item)
  return {
    ...item,
    kind: 'text',
    control: 'model',
    pickOnly: true,
    value: current || null,
    options: [
      ...options.map(optionOf),
      ...(current && !options.some((o) => o.id === current) ? [savedOption(current)] : []),
    ],
  }
}

function choiceItem(item: SettingItem, options: ChatOption[]): SettingItem {
  const saved = Array.isArray(item.value) ? item.value.map(String) : []
  return {
    ...item,
    kind: 'list',
    control: 'checks',
    allowNone: true,
    options: [
      ...options.map(optionOf),
      ...saved.filter((id) => !options.some((o) => o.id === id)).map(savedOption),
    ],
  }
}

function effortItem(item: SettingItem, otherProvider: boolean): SettingItem {
  return {
    ...item,
    kind: 'select',
    control: undefined,
    options: EFFORTS.map((value) => ({
      value,
      label: value.charAt(0).toUpperCase() + value.slice(1),
      unavailable: value === 'max' && otherProvider ? OTHER_PROVIDER_EFFORTS : undefined,
    })),
  }
}

function noteItem(chat: ChatModels, last: LastChatModel): SettingItem {
  const kai = chat.engine === 'kai-agent'
  return {
    key: CHAT_MODEL_NOTE,
    area: 'ai',
    group: CHAT_MODELS_GROUP,
    essential: CHAT_SETTINGS[CONVERSATION]?.essential ?? null,
    label: 'Model for chat',
    tier: 'basic',
    kind: 'readonly',
    value: kai
      ? (last?.name ?? 'Set by whoever runs the server')
      : 'Chosen by Claude Code, unless an agent is set to its own model',
    defaultValue: null,
    source: 'default',
    effect: 'live',
    help: kai
      ? `${last ? 'Chat’s last answer came from this model. ' : ''}This instance’s chat engine takes its model from how the server is set up, so whoever runs the server changes it.`
      : 'This instance’s chat engine, Claude Code, picks its own model. To run an agent on another model, set it in the agent’s settings.',
  }
}

export function chatModelItems(
  items: SettingItem[],
  chat: ChatModels | null | undefined,
  last: LastChatModel,
): SettingItem[] {
  if (!chat) return []
  if (!chat.sets_models) return [noteItem(chat, last)]
  const byKey = new Map(items.map((i) => [i.key, i]))
  const named = new Set(chat.options.filter((o) => !o.claude).map((o) => o.id))
  const placed = ORDER.flatMap((key) => {
    const item = byKey.get(key)
    if (!item) return []
    if (key === CONVERSATION) return [fixedModel(item, chat)]
    if (key === WORK) return [compact(fixedModel(item, chat))]
    if (key === CHOICE) return [choiceItem(item, chat.options)]
    const tier = TIERS.find((t) => key === tierModel(t) || key === tierEffort(t))
    if (tier && key === tierModel(tier)) return [compact(tierModelItem(item, chat.options))]
    if (tier) {
      const model = byKey.get(tierModel(tier))
      return [effortItem(item, !!model && named.has(shown(model)))]
    }
    if (key.endsWith('.reasoning_effort')) return [effortItem(item, false)]
    return [item]
  })
  return placed
}

export function afterGroup(
  items: SettingItem[],
  group: string,
  added: SettingItem[],
): SettingItem[] {
  const at = items.map((i) => i.group).lastIndexOf(group) + 1
  const cut = at > 0 ? at : items.length
  return [...items.slice(0, cut), ...added, ...items.slice(cut)]
}
