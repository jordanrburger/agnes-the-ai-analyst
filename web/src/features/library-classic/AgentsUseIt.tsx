import { displayName } from './display'
import { Button, Switch, Tooltip } from '@keboola/design'
import { Check } from '@keboola/design/icons'
import { SIGN_IN_WORDS, SignInStatus } from '../../patterns'
import { AVAILABLE, IN_STACK, isChild, signInState, type Entry } from './types'

export type AgentsState =
  | { mode: 'none' }
  | { mode: 'toggle'; on: boolean }
  | { mode: 'locked'; on: boolean; reason: string }
  | { mode: 'always'; label: string; reason: string }

const needsSignIn = (entry: Entry) => {
  const signIn = signInState(entry)
  return signIn !== null && signIn !== 'connected'
}

const ALWAYS_AVAILABLE = new Set(['data_package', 'recipe', 'memory_domain', 'mcp_source'])

const ALWAYS_USED: Record<string, string> = {
  data_package:
    'You can query this package because you have access to it. An agent uses it once you attach it.',
  recipe: 'Runs when a question you ask matches it.',
  memory_domain: 'Taken into account in your chats. An agent uses it once you attach it.',
}

function always(entry: Entry): AgentsState {
  const { connection, page } = entry
  if (entry.section.key === 'files')
    return {
      mode: 'always',
      label: '',
      reason:
        page.visibility === 'private'
          ? 'You can search this. It is private, so nobody else can. An agent uses it once you attach it.'
          : 'You can search this, and so can everyone it is shared with. An agent uses it once you attach it.',
    }
  if (entry.section.key === 'mcp_source') {
    if (connection?.scope !== 'per_user')
      return {
        mode: 'always',
        label: '',
        reason: 'You can use these tools. An agent uses them once you attach them.',
      }
    const signIn = signInState(entry)
    return signIn === 'connected'
      ? {
          mode: 'always',
          label: '',
          reason: 'These tools run as you, in your chats and in agents you attach them to.',
        }
      : {
          mode: 'always',
          label: SIGN_IN_WORDS[signIn ?? 'needed'],
          reason: 'You can use these tools once you sign in.',
        }
  }
  return { mode: 'always', label: '', reason: ALWAYS_USED[entry.section.key] ?? '' }
}

export function agentsState(entry: Entry): AgentsState {
  const { page, access } = entry
  const on = page.stack_state === IN_STACK
  if (isChild(entry)) return { mode: 'none' }
  if (entry.section.key === 'files') return always(entry)
  if (page.stack_state !== IN_STACK && page.stack_state !== AVAILABLE) return { mode: 'none' }
  if (ALWAYS_AVAILABLE.has(entry.section.key) && on && page.stack_locked) return always(entry)
  const action = on ? access.actions?.remove : access.actions?.add
  const reason = page.stack_title || action?.label || ''
  if (page.stack_locked || !action?.available) {
    return { mode: 'locked', on, reason: (on ? action?.label : null) || reason }
  }
  return { mode: 'toggle', on }
}

export function alwaysUsedText(entry: Entry): string | null {
  const state = agentsState(entry)
  return state.mode === 'always' ? state.reason : null
}

export const stackAnchor = (on: boolean) =>
  on ? { 'data-stack-badge': '' } : { 'data-add-to-stack': '' }

export interface AgentsUseItProps {
  entry: Entry
  onToggle: (entry: Entry, next: boolean) => void
}

export const isActionable = (entry: Entry) => agentsState(entry).mode === 'toggle'

export const isAddedByAdmin = (entry: Entry) => {
  const state = agentsState(entry)
  return state.mode === 'locked' && state.on
}

export const isAlwaysUsed = (entry: Entry) => agentsState(entry).mode === 'always'

function cellValue(entry: Entry): string {
  const state = agentsState(entry)
  if (state.mode === 'toggle') return 'toggle'
  if (state.mode === 'always') return needsSignIn(entry) ? 'sign-in' : state.label
  if (state.mode === 'locked') return state.on ? 'Always on' : 'Off'
  return ''
}

export function showsAgentsColumn(rows: readonly Entry[]): boolean {
  const values = new Set(rows.map(cellValue).filter(Boolean))
  return values.has('toggle') || values.size > 1
}

export function AgentsUseIt({ entry, onToggle }: AgentsUseItProps) {
  const state = agentsState(entry)
  if (state.mode === 'none') return null
  const label = `Agents use ${displayName(entry)}`
  if (state.mode === 'toggle') {
    return (
      <Switch
        aria-label={label}
        checked={state.on}
        onCheckedChange={(next) => onToggle(entry, next)}
        {...stackAnchor(state.on)}
      />
    )
  }
  if (state.mode === 'always') {
    if (!state.label) return null
    return (
      <Tooltip tooltip={state.reason} triggerAsChild>
        <span
          className={
            needsSignIn(entry)
              ? 'tw:whitespace-nowrap tw:text-sm'
              : 'tw:whitespace-nowrap tw:text-sm tw:text-muted-foreground'
          }
          tabIndex={0}
          aria-label={`${label}: ${state.label}. ${state.reason}`}
          data-row-activate-ignore
        >
          {needsSignIn(entry) ? <SignInStatus state={signInState(entry)!} /> : state.label}
        </span>
      </Tooltip>
    )
  }
  const reason = state.reason || 'Managed by your admin'
  const status = state.on ? 'Always on' : 'Off'
  return (
    <Tooltip tooltip={reason} triggerAsChild>
      <span
        className="tw:whitespace-nowrap tw:text-sm tw:text-muted-foreground"
        tabIndex={0}
        aria-label={`${label}: ${status}. ${reason}`}
        data-row-activate-ignore
      >
        {status}
      </span>
    </Tooltip>
  )
}

export interface CardActionProps extends AgentsUseItProps {
  onDetails: (entry: Entry) => void
}

export function CardAction({ entry, onToggle, onDetails }: CardActionProps) {
  const state = agentsState(entry)
  if (state.mode === 'toggle')
    return (
      <Tooltip
        tooltip={state.on ? 'Your agents use it. Select to remove it.' : 'Let your agents use it'}
        triggerAsChild
      >
        <Button
          type="button"
          size="small"
          variant={state.on ? 'invisible' : 'secondary'}
          aria-pressed={state.on}
          aria-label={`Add ${displayName(entry)} to your agents`}
          onClick={() => onToggle(entry, !state.on)}
          data-row-activate-ignore
          {...stackAnchor(state.on)}
        >
          {state.on ? (
            <>
              <Check aria-hidden size={14} />
              Added
            </>
          ) : (
            'Add'
          )}
        </Button>
      </Tooltip>
    )
  if (state.mode === 'always' && needsSignIn(entry))
    return (
      <Button
        type="button"
        size="small"
        variant="secondary"
        onClick={() => onDetails(entry)}
        data-row-activate-ignore
      >
        Sign in
      </Button>
    )
  return null
}
