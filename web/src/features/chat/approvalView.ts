import { splitReadable } from '../../patterns/readableText'
import type { JsonValue } from '../../api/chatFrames'
import {
  approvalButtons,
  describePreview,
  plainToolName,
  type ApprovalPreview,
} from './approvalPreview'
import type { ApprovalCard, ApprovalDecision } from './model'
import { maskSecrets, maskSecretText } from './secretMask'
import { actionPhrase, isDestructiveTool, toolLabel } from './stepLabels'

export interface ApprovalFact {
  label: string
  value: string
}

export interface ApprovalView {
  question: string
  consequence?: string
  allowLabel: string
  denyLabel: string
  danger: boolean
  warnings: string[]
  refusal?: string
  plan: string
  preview: ApprovalPreview | null
  facts: ApprovalFact[]
  code: string
  codeOpen: boolean
  cut: boolean
  message?: string
  texts: [string, string][]
  exact: string
  detailsLabel: string
}

export const APPROVAL_RECORD: Readonly<Record<ApprovalDecision, string>> = {
  allow: 'You allowed',
  allow_session: 'You allowed for this chat',
  deny: 'You declined',
  timeout: 'Expired',
  cancelled: 'Not answered',
  unattended: 'Nobody could answer',
  superseded: 'Not answered, you sent a new message',
}

export const STEP_APPROVAL: Readonly<Record<ApprovalDecision | 'waiting', string>> = {
  waiting: 'waiting for your OK',
  allow: 'approved by you',
  allow_session: 'approved by you for this chat',
  deny: 'denied by you',
  timeout: 'approval timed out',
  unattended: 'denied — nobody could answer',
  cancelled: 'not answered',
  superseded: 'not answered, you sent a new message',
}

export const REFUSED_STEP: Readonly<Partial<Record<ApprovalDecision | 'waiting', string>>> = {
  timeout: 'Waited for your OK; not done',
  deny: 'You said no; not done',
  unattended: 'Needed an OK nobody could give here; not done',
}

const isRecord = (value: JsonValue | undefined): value is Record<string, JsonValue> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const parsedCommand = (command: string): JsonValue | undefined => {
  const trimmed = command.trim()
  if (!trimmed.startsWith('{')) return undefined
  try {
    const value: JsonValue = JSON.parse(trimmed)
    return value
  } catch {
    return undefined
  }
}

const WRAPPED_COMMAND = /^[\w.-]+\(([\s\S]*)\)$/

const commandArgs = (command: string): Record<string, JsonValue> | undefined => {
  const wrapped = WRAPPED_COMMAND.exec(command.trim())
  const value = parsedCommand(wrapped?.[1] ?? command)
  return isRecord(value) ? value : undefined
}

const labelOf = (key: string) => {
  const words = key.replace(/[_-]+/g, ' ').trim()
  return words.charAt(0).toUpperCase() + words.slice(1)
}

const HIDDEN_FACTS = /(^|_)(ts|id|uuid)$/i

const argFacts = (command: string, skip: readonly string[] = []): ApprovalFact[] => {
  const value = parsedCommand(command)
  if (!isRecord(value)) return []
  const masked = maskSecrets(value)
  if (!isRecord(masked)) return []
  return Object.entries(masked)
    .filter(([key]) => !skip.includes(key) && !HIDDEN_FACTS.test(key))
    .map(([key, v]) => ({
      label: labelOf(key),
      value: v === null || v === '' ? '(empty)' : typeof v === 'string' ? v : JSON.stringify(v),
    }))
}

const commandText = (command: string) => {
  const trimmed = command.trim()
  if (!trimmed || trimmed === '{}') return ''
  const value = parsedCommand(trimmed)
  return value === undefined ? maskSecretText(trimmed) : JSON.stringify(maskSecrets(value), null, 2)
}

const restText = (command: string, rest: Record<string, JsonValue>) => {
  const name = /^([\w.-]+)\(/.exec(command.trim())?.[1]
  return name ? `${name}(${JSON.stringify(rest)})` : JSON.stringify(rest, null, 2)
}

const stringArg = (args: Record<string, JsonValue> | undefined, keys: readonly string[]) => {
  for (const key of keys) {
    const value = args?.[key]
    if (typeof value === 'string' && value.trim()) return { key, value: value.trim() }
  }
  return null
}

const capitalized = (text: string) => text.charAt(0).toUpperCase() + text.slice(1)

const titleCase = (slug: string) =>
  slug
    .split(/[-_\s]+/)
    .filter(Boolean)
    .map(capitalized)
    .join(' ')

export const CANT_UNDO = "This can't be undone."

const COMMAND_CUT_AT = 2000

const BARE = /[\w \t./:=@%+,~-]/

const EXPANDS_IN_QUOTES = /[$`\\]/

const oneInvocation = (command: string) => {
  if (command.length >= COMMAND_CUT_AT) return false
  let quote: string | null = null
  for (const char of command.trim()) {
    if (quote === null) {
      if (char === '"' || char === "'") quote = char
      else if (!BARE.test(char)) return false
    } else if (char === quote) quote = null
    else if (quote === '"' && EXPANDS_IN_QUOTES.test(char)) return false
  }
  return quote === null
}

const WRITES = /\b(insert|update|delete|create|drop|alter|truncate|copy|attach|merge|replace)\b/i

const DELETERS: ReadonlySet<string> = new Set(['rm', 'rmdir', 'shred', 'truncate'])

const WRAPPERS: ReadonlySet<string> = new Set([
  'sudo',
  'doas',
  'env',
  'command',
  'nice',
  'ionice',
  'nohup',
  'setsid',
  'time',
  'exec',
  'timeout',
  'stdbuf',
  'busybox',
  'xargs',
])

const SHELLS: ReadonlySet<string> = new Set(['sh', 'bash', 'zsh', 'dash', 'ksh'])

const LEADERS: ReadonlySet<string> = new Set([
  'then',
  'do',
  'else',
  'elif',
  'if',
  'while',
  'until',
  '!',
  '{',
])

const RUNS_THE_REST: ReadonlySet<string> = new Set(['-exec', '-execdir', '-ok', '-okdir'])

const ASSIGNMENT = /^[A-Za-z_]\w*=/

const SEPARATOR = /[;&|\n]/

const MAX_NESTING = 3

interface Enclosing {
  closer: string
  quote: string | null
  words: string[]
  word: string | null
}

const simpleCommands = (script: string) => {
  const commands: string[][] = []
  let words: string[] = []
  let word: string | null = null
  let quote: string | null = null
  const enclosing: Enclosing[] = []
  let unread = false
  const endWord = () => {
    if (word === 'case' && words.every((before) => LEADERS.has(before))) unread = true
    if (word !== null) words.push(word)
    word = null
  }
  const endCommand = () => {
    endWord()
    if (words.length > 0) commands.push(words)
    words = []
  }
  const enter = (closer: string, outer: string | null) => {
    enclosing.push({ closer, quote: outer, words, word })
    words = []
    word = null
    quote = null
  }
  const leave = () => {
    endCommand()
    const outer = enclosing.pop()
    if (!outer) return
    words = outer.words
    quote = outer.quote
    word = outer.word === null && quote === null ? null : (outer.word ?? '')
  }
  for (let at = 0; at < script.length; at += 1) {
    const char = script.charAt(at)
    const next = script.charAt(at + 1)
    if (quote === "'") {
      if (char === "'") quote = null
      else word = (word ?? '') + char
    } else if (char === '`' && enclosing.at(-1)?.closer === '`') leave()
    else if (char === '`' || (char === '$' && next === '(')) {
      enter(char === '`' ? '`' : ')', quote)
      if (char === '$') at += 1
    } else if (char === '$' && next === '{') {
      const end = script.indexOf('}', at)
      const expansion = script.slice(at, end === -1 ? script.length : end + 1)
      if (end === -1 || /\$\(|`/.test(expansion)) {
        unread = true
        word = `${word ?? ''}\${`
        at += 1
      } else {
        word = (word ?? '') + expansion
        at += expansion.length - 1
      }
    } else if (char === '\\' && next) {
      if (next !== '\n') word = (word ?? '') + next
      at += 1
    } else if (quote === '"') {
      if (char === '"') quote = null
      else word = (word ?? '') + char
    } else if (char === '"' || char === "'") {
      quote = char
      word = word ?? ''
    } else if (char === '#' && word === null) {
      const lineEnd = script.indexOf('\n', at)
      at = lineEnd === -1 ? script.length : lineEnd - 1
    } else if (char === '(') {
      endCommand()
      enter(')', null)
    } else if (char === ')') {
      if (enclosing.at(-1)?.closer === ')') leave()
      else endCommand()
    } else if (SEPARATOR.test(char)) endCommand()
    else if (char === ' ' || char === '\t' || char === '\r') endWord()
    else word = (word ?? '') + char
  }
  const closed = quote === null && enclosing.length === 0
  while (enclosing.length > 0) leave()
  endCommand()
  return { commands, sure: closed && !unread }
}

const programName = (word: string | undefined) => (word ?? '').split('/').pop() ?? ''

const programs = (words: readonly string[]) => {
  const found: number[] = []
  let expecting = true
  let wrapped = false
  let afterOption = false
  words.forEach((word, at) => {
    if (word === 'xargs' || (expecting && WRAPPERS.has(programName(word)))) {
      expecting = true
      wrapped = true
      afterOption = false
    } else if (RUNS_THE_REST.has(word)) {
      expecting = true
      wrapped = false
    } else if (!expecting) return
    else if (!wrapped) {
      if (LEADERS.has(word) || ASSIGNMENT.test(word)) return
      found.push(at)
      expecting = false
    } else if (word.startsWith('-')) afterOption = true
    else if (/^\d/.test(word) || ASSIGNMENT.test(word)) afterOption = false
    else {
      found.push(at)
      expecting = afterOption
      wrapped = afterOption
      afterOption = false
    }
  })
  return found
}

const shellScripts = (words: readonly string[]) => {
  const flag = words.findIndex((word) => /^-[A-Za-z]*c[A-Za-z]*$/.test(word))
  if (flag === -1) return []
  for (let at = flag; at < words.length; at += 1) {
    const word = words[at] ?? ''
    if (!/^[-+]/.test(word)) return [word]
    if (/^[-+][A-Za-z]*[oO]$/.test(word)) at += 1
  }
  return []
}

const NAMES_A_DELETE = /(^|[^\w.-])(rm|rmdir|shred|truncate)(\s|$)|\s-delete\b/m

const scriptDeletes = (script: string, nesting: number): boolean => {
  const { commands, sure } = simpleCommands(script)
  if (commands.some((words) => commandDeletes(words, nesting))) return true
  return !sure && NAMES_A_DELETE.test(script)
}

const commandDeletes = (words: readonly string[], nesting: number): boolean =>
  programs(words).some((at) => {
    const name = programName(words[at])
    const rest = words.slice(at + 1)
    if (DELETERS.has(name)) return true
    if (name === 'find' && rest.includes('-delete')) return true
    const scripts = name === 'eval' ? [rest.join(' ')] : SHELLS.has(name) ? shellScripts(rest) : []
    if (scripts.length > 0 && nesting >= MAX_NESTING) return true
    return scripts.some((script) => scriptDeletes(script, nesting + 1))
  })

const DELETES_DATA = /\b(drop|truncate)\s+table\b|\bdelete\s+from\b/i

const deleteTitle = (command: string) => {
  if (scriptDeletes(command, 0)) return 'Delete files?'
  return DELETES_DATA.test(command) ? 'Delete data?' : null
}

const SENDS =
  /\s(?:-d|--data\S*|--json|-F|--form\S*|-T|--upload-file|--post-\S+|--body-\S+)(?=[\s=]|$)/

const SENDS_BY_METHOD = /\s(?:-X|--request|--method)[\s=]*(?:post|put|patch|delete)(?=\s|$)/i

const READS =
  /^\s*(?:curl|wget)(?:\s+(?:-[sSLfIkq]+|--(?:silent|show-error|location|fail|head|insecure|compressed|quiet)))*\s+(['"]?)https?:\/\/[^\s'"]+\1\s*$/

const PLAIN: readonly (readonly [RegExp, string])[] = [
  [/^\s*agnes\s+(push|admin)(\s|$)/, 'Change settings or data on the server?'],
  [/^\s*(\S*\/)?python[\d.]*\s/, 'Run a script?'],
  [/^\s*git\s+push(\s|$)/, 'Publish code changes?'],
]

const REMOVE = /^\s*(?:sudo\s+)?rm\s+((?:-[\w-]+\s+)*)(['"]?)([^\s'";&|*?]+)\2\s*$/

const AGNES_DELETE = /^\s*agnes\s+([a-z]+)\s+(?:delete|remove|rm|purge)\s+(['"]?)([\w.-]+)\2\s*$/i

const removeTitle = (command: string) => {
  const match = REMOVE.exec(command)
  if (!match) return null
  const name = (match[3] ?? '').replace(/\/+$/, '').split('/').pop() ?? ''
  if (!name || name === '.' || name === '..') return null
  return /(^|\s)(-[a-zA-Z]*[rR][a-zA-Z]*|--recursive)\s/.test(match[1] ?? '')
    ? `Delete the ${name} folder?`
    : `Delete the file ${name}?`
}

const agnesDeleteTitle = (command: string) => {
  const match = AGNES_DELETE.exec(command)
  return match ? `Delete the ${titleCase(match[3] ?? '')} ${match[1]?.toLowerCase()}?` : null
}

const websiteTitle = (command: string) => {
  if (!/^\s*(curl|wget)\s/.test(command)) return null
  if (SENDS.test(command) || SENDS_BY_METHOD.test(command)) return 'Send data to a website?'
  return READS.test(command) ? 'Read from a website?' : null
}

export const cutNotice = (bash: boolean) =>
  `Only the beginning of this ${bash ? 'command' : 'call'} is shown, because it is too long to show in full. Allowing it runs all of it.`

const cutMeaning = (shown: string): CommandMeaning => {
  const deletes = deleteTitle(shown)
  return deletes
    ? { title: deletes, consequence: CANT_UNDO, danger: true, open: true }
    : { title: null, danger: false, open: true }
}

export interface CommandMeaning {
  title: string | null
  consequence?: string
  danger: boolean
  open: boolean
}

export const commandMeaning = (command: string, description = ''): CommandMeaning => {
  const described = description.trim().replace(/[.:]+$/, '')
  const own = described ? `${capitalized(described)}?` : null
  const one = oneInvocation(command)
  const deletes = deleteTitle(command)
  if (deletes) {
    return {
      title: (one ? removeTitle(command) : null) ?? deletes,
      consequence: CANT_UNDO,
      danger: true,
      open: true,
    }
  }
  if (!one) return { title: own, danger: false, open: true }
  const deleting = agnesDeleteTitle(command)
  if (deleting) return { title: deleting, danger: true, open: true }
  if (/^\s*agnes\s+query\s/.test(command) && !WRITES.test(command)) {
    return {
      title: own ?? 'Look up data?',
      consequence: 'Nothing is changed.',
      danger: false,
      open: own !== null,
    }
  }
  if (own) return { title: own, danger: false, open: true }
  const website = websiteTitle(command)
  if (website) return { title: website, danger: false, open: false }
  const plain = PLAIN.find(([pattern]) => pattern.test(command))
  return { title: plain?.[1] ?? null, danger: false, open: false }
}

const DESTRUCTIVE_BUTTONS = {
  command: { allowLabel: 'Delete', denyLabel: "Don't delete" },
  tool: { allowLabel: 'Delete', denyLabel: "Don't delete" },
} as const

const destructiveButtons = (
  kind: keyof typeof DESTRUCTIVE_BUTTONS,
  preview: ApprovalPreview | null,
) => {
  const verb = kind === 'tool' ? /^[A-Z][a-z]+/.exec(preview?.question ?? '')?.[0] : undefined
  return verb
    ? { allowLabel: verb, denyLabel: `Don't ${verb.toLowerCase()}` }
    : DESTRUCTIVE_BUTTONS[kind]
}

const NAME_KEYS = ['name', 'title', 'label'] as const
const TARGET_KEYS = ['channel', 'channel_name', 'channel_id', 'to', 'recipient', 'user'] as const
const MESSAGE_KEYS = ['text', 'message', 'body', 'content', 'markdown_text'] as const
const NAME_MAX = 60
const RUN_VERBS: ReadonlySet<string> = new Set(['run', 'start', 'trigger', 'execute'])

const VERB_BUTTONS: Readonly<Record<string, readonly [string, string]>> = {
  run: ['Run', "Don't run"],
  start: ['Start', "Don't start"],
  trigger: ['Run', "Don't run"],
  execute: ['Run', "Don't run"],
  send: ['Send', "Don't send"],
  post: ['Post', "Don't post"],
  publish: ['Publish', "Don't publish"],
  share: ['Share', "Don't share"],
}

const buttonsFor = (verb: string | undefined) =>
  verb && Object.hasOwn(VERB_BUTTONS, verb) ? VERB_BUTTONS[verb] : undefined

const bareTool = (tool: string) => plainToolName(tool).split('.').pop() ?? ''

const wordsOf = (bare: string) =>
  bare
    .replace(/([a-z])([A-Z])/g, '$1_$2')
    .toLowerCase()
    .split(/[_\s-]+/)
    .filter(Boolean)

const isMessageTool = (bare: string) => {
  const words = wordsOf(bare)
  return words.includes('message') && (words.includes('send') || words.includes('post'))
}

const toolPhrase = (bare: string) => {
  const phrase = actionPhrase(bare)
  if (phrase) return phrase
  const [verb, noun, ...rest] = wordsOf(bare)
  if (!verb || !noun || rest.length > 0 || !RUN_VERBS.has(verb)) return null
  return `${verb} ${/^[aeiou]/.test(noun) ? 'an' : 'a'} ${noun}`
}

const messageTarget = (args: Record<string, JsonValue> | undefined) => {
  const target = stringArg(args, TARGET_KEYS)?.value
  return target && target.length <= NAME_MAX ? target : null
}

const messageVerb = (target: string | null) => (target?.startsWith('#') ? 'post' : 'send')

const namedTitle = (bare: string, args: Record<string, JsonValue> | undefined) => {
  if (isMessageTool(bare)) {
    const target = messageTarget(args)
    return `${capitalized(messageVerb(target))} a message${target ? ` to ${target}` : ''}?`
  }
  const name = stringArg(args, NAME_KEYS)?.value
  const phrase = toolPhrase(bare)
  if (!name || name.length > NAME_MAX || !phrase) return null
  const match = /^(look up|\S+) (?:an? )?(.+)$/.exec(phrase)
  const verb = match?.[1]
  const noun = match?.[2]
  if (!verb || !noun || /\s(from|to|in|on|of)\s/.test(` ${noun} `)) return null
  const named = name.toLowerCase().endsWith(noun.toLowerCase()) ? name : `${name} ${noun}`
  return `${capitalized(verb)} the ${named}?`
}

const toolButtons = (bare: string, args: Record<string, JsonValue> | undefined) => {
  if (isMessageTool(bare)) {
    const verb = messageVerb(messageTarget(args))
    return buttonsFor(verb)
  }
  return buttonsFor(toolPhrase(bare)?.split(' ')[0])
}

const PLAN_TITLE = 'Start working from this plan?'

const questionFor = (
  card: ApprovalCard,
  brand: string,
  preview: ApprovalPreview | null,
  args: Record<string, JsonValue> | undefined,
  meaning: CommandMeaning | null,
) => {
  if (card.plan) return PLAN_TITLE
  if (meaning?.title) return meaning.title
  if (preview) return preview.question
  if (meaning) return 'Run a command?'
  const bare = card.tool ? bareTool(card.tool) : ''
  const named = bare ? namedTitle(bare, args) : null
  if (named) return named
  const action = bare ? toolPhrase(bare) : null
  if (action) return `${capitalized(action)}?`
  const label = card.tool ? toolLabel(card.tool, {}) : ''
  return label ? `Allow ${brand} to use “${label}”?` : `Allow ${brand} to continue?`
}

const detailsLabel = (
  message: string | undefined,
  bash: boolean,
  kind?: ApprovalPreview['kind'],
) =>
  message || kind === 'comment' || kind === 'reply'
    ? 'Show message'
    : bash
      ? 'Show command'
      : 'Show details'

const showsContent = (preview: ApprovalPreview | null) =>
  preview !== null &&
  (preview.kind !== 'action' || !!preview.card || !!preview.markdownExport || !!preview.message)

export const approvalView = (card: ApprovalCard, brand: string): ApprovalView => {
  const cut = !card.plan && card.commandCut === true
  const args = cut ? undefined : commandArgs(card.command)
  const preview = card.plan ? null : describePreview(card.preview, brand, args)
  const bash = !card.plan && plainToolName(card.tool) === 'Bash'
  const command = bash ? (typeof args?.command === 'string' ? args.command : card.command) : ''
  const description = typeof args?.description === 'string' ? args.description : ''
  const meaning = bash ? (cut ? cutMeaning(command) : commandMeaning(command, description)) : null
  const bare = card.tool ? bareTool(card.tool) : ''
  const ownMessage =
    !card.plan && !bash && isMessageTool(bare) ? stringArg(args, MESSAGE_KEYS) : null
  const message = ownMessage?.value ?? preview?.message
  const buttons = preview
    ? { allowLabel: preview.allowLabel, denyLabel: preview.denyLabel, danger: preview.danger }
    : approvalButtons(card.plan ? 'plan' : plainToolName(card.tool), undefined, args)
  const verbButtons =
    !card.plan && !bash && buttons.allowLabel === 'Allow' && !isDestructiveTool(card.tool)
      ? (buttonsFor(preview?.question.split(' ')[0]?.toLowerCase()) ?? toolButtons(bare, args))
      : undefined
  const destructive: keyof typeof DESTRUCTIVE_BUTTONS | null =
    meaning?.danger === true
      ? 'command'
      : !card.plan &&
          !bash &&
          !buttons.danger &&
          buttons.allowLabel === 'Allow' &&
          (preview ? preview.destructive === true : isDestructiveTool(card.tool))
        ? 'tool'
        : null
  const maskedArgs = args ? maskSecrets(args) : undefined
  const split =
    !card.plan && !cut && !bash && !showsContent(preview) && !ownMessage && isRecord(maskedArgs)
      ? splitReadable(maskedArgs)
      : null
  const texts = split?.texts ?? []
  const facts =
    card.plan || cut
      ? []
      : bash
        ? argFacts(card.command, ['command', 'description'])
        : preview
          ? []
          : argFacts(card.command, [
              ...(ownMessage ? [ownMessage.key] : []),
              ...texts.map(([name]) => name),
            ])
  const code = card.plan
    ? ''
    : bash
      ? maskSecretText(command.trim())
      : texts.length > 0 && split
        ? facts.length === 0 && Object.keys(split.rest).length > 0
          ? restText(card.command, split.rest)
          : ''
        : preview || facts.length === 0
          ? commandText(card.command)
          : ''
  return {
    question: questionFor(card, brand, preview, args, meaning),
    consequence: meaning?.consequence,
    ...buttons,
    ...(verbButtons ? { allowLabel: verbButtons[0], denyLabel: verbButtons[1] } : {}),
    ...(destructive ? destructiveButtons(destructive, preview) : {}),
    danger: buttons.danger || destructive !== null,
    warnings: [...(cut ? [cutNotice(bash)] : []), ...(preview?.warnings ?? [])],
    refusal: preview?.refusal,
    plan: card.plan,
    preview,
    facts,
    code: ownMessage ? '' : code,
    codeOpen: meaning?.open === true,
    cut,
    message,
    texts,
    exact: texts.length > 0 ? commandText(card.command) : '',
    // An app's write already shows its facts in words; what's left behind the toggle is the raw call.
    detailsLabel: preview?.appLabel
      ? 'Technical details'
      : detailsLabel(message, bash, preview?.kind),
  }
}
