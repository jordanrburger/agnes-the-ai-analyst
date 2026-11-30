import { AppLink } from '../../patterns/AppLink'
import { Badge, Button } from '@keboola/design'
import {
  IndexBody,
  Note,
  StatusMark,
  type SignInState as SignInWord,
  type Column,
  type DetailSection,
  type PageHeaderFact,
  type PageHeaderProps,
  type PageHeaderStatus,
} from '../../patterns'
import type { SourceDetail, SourceTool } from './types'

const NOT_GRANTED = 'Not granted to your groups'

const writesBlocked = (tool: SourceTool) =>
  !tool.allowed || (!tool.agents_allowed && tool.agents_refusal === 'mutating_not_allowed')

const notGranted = (tool: SourceTool) => !writesBlocked(tool) && !tool.agents_allowed

function ToolPermission({ tool }: { tool: SourceTool }) {
  if (writesBlocked(tool)) return <StatusMark tone="unavailable" label="Writes not allowed" />
  if (notGranted(tool)) return <StatusMark tone="unavailable" label={NOT_GRANTED} />
  return tool.mutating ? (
    <Badge variant="pill" color="orange-inverse">
      Can change data
    </Badge>
  ) : (
    <Badge variant="pill" color="gray-inverse">
      Read-only
    </Badge>
  )
}

interface SignInState {
  state: SignInWord
  hint: string
  action: string
  primary: boolean
}

function signInState(source: SourceDetail): SignInState {
  if (source.state === 'connected') {
    return {
      state: 'connected',
      hint: 'Your agents use this connection as you.',
      action: 'Manage your sign-in',
      primary: false,
    }
  }
  if (source.state === 'expired') {
    return {
      state: 'expired',
      hint: 'Your agents cannot use this connection until you sign in again.',
      action: 'Sign in again',
      primary: true,
    }
  }
  return {
    state: 'needed',
    hint: 'Your agents cannot use this connection until you sign in.',
    action: 'Sign in',
    primary: true,
  }
}

const TOOL_COLUMNS: Column<SourceTool>[] = [
  {
    id: 'tool',
    header: 'Tool',
    cell: (tool) => (
      <>
        <div>
          <strong>{tool.name}</strong>
        </div>
        {tool.description && <div>{tool.description}</div>}
      </>
    ),
  },
  {
    id: 'status',
    header: 'Status',
    cell: (tool) => <ToolPermission tool={tool} />,
  },
]

const signInHref = (source: SourceDetail) =>
  `/settings/connections?source=${encodeURIComponent(source.id)}`

export function headerSignIn(
  source: SourceDetail,
): Pick<PageHeaderProps, 'status' | 'primaryAction' | 'secondaryAction'> {
  if (source.scope !== 'per_user') return {}
  const state = signInState(source)
  const status: PageHeaderStatus = { signIn: state.state }
  if (state.primary) {
    return {
      status,
      primaryAction: (
        <Button asChild>
          <AppLink href={signInHref(source)}>{state.action}</AppLink>
        </Button>
      ),
    }
  }
  return {
    status,
    secondaryAction: (
      <Button asChild variant="secondary">
        <AppLink href={signInHref(source)}>{state.action}</AppLink>
      </Button>
    ),
  }
}

export function connectionSubtitle(source: SourceDetail): string {
  if (source.scope !== 'per_user')
    return 'An external system your agents can use. Your workspace is signed in for everyone.'
  if (source.state === 'connected')
    return 'An external system your agents can use. It runs on your own sign-in.'
  return `An external system your agents can use. ${signInState(source).hint}`
}

export function headerFacts(source: SourceDetail): PageHeaderFact[] {
  const count = source.tools.filter((t) => t.allowed).length
  const writes = source.tools.filter((t) => t.allowed && t.mutating).length
  const blocked = source.tools.filter(writesBlocked).length
  const ungranted = source.tools.filter(notGranted).length
  return [
    { label: 'Tools', value: count },
    { label: 'Can change data', value: writes || 'None' },
    ...(blocked > 0 ? [{ label: 'Writes not allowed', value: blocked }] : []),
    ...(ungranted > 0 ? [{ label: NOT_GRANTED, value: ungranted }] : []),
  ]
}

export function connectionNotes(source: SourceDetail) {
  const blocked = source.tools.some(writesBlocked)
  const ungranted = source.tools.some(notGranted)
  if (!blocked && !ungranted) return null
  return (
    <Note tone="warn" id="conn-blocked">
      {blocked &&
        'Your agents cannot call a tool marked “Writes not allowed”. It changes data, and an admin has not allowed writes for any of your groups. '}
      {ungranted &&
        `Agents you create cannot call a tool marked “${NOT_GRANTED}”. You can call it as an admin, in your own chats too, but an agent gets only the tools granted to its owner's groups. Grant it to one of your groups in MCP sources.`}
    </Note>
  )
}

export function mainSections(source: SourceDetail): DetailSection[] {
  return [
    {
      id: 'conn-tools',
      title: 'Tools',
      body: (
        <IndexBody
          columns={TOOL_COLUMNS}
          rows={source.tools}
          rowKey={(tool) => tool.name}
          state={source.tools.length > 0 ? 'ready' : 'empty'}
          messages={{
            loading: 'Loading tools…',
            empty: 'This connection offers no tools yet. An admin adds them in MCP sources.',
          }}
        />
      ),
    },
  ]
}

export function asideSections(source: SourceDetail): DetailSection[] {
  const reaches = source.tools.some((t) => t.allowed && t.agents_allowed)
  return [
    {
      id: 'conn-access',
      title: 'Access',
      body: (
        <p>
          {reaches
            ? 'An admin decides which connections your groups get. Your agents can use this one already.'
            : 'An admin decides which connections your groups get. None of its tools is granted to your groups yet, so agents you create cannot use it.'}
        </p>
      ),
    },
  ]
}
