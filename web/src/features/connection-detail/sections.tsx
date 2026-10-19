import { Badge, Button } from '@keboola/design'
import {
  IndexBody,
  Note,
  type Column,
  type DetailSection,
  type PageHeaderFact,
  type PageHeaderProps,
} from '../../patterns'
import type { SourceDetail, SourceTool } from './types'

type BadgeColor = 'green-inverse' | 'orange-inverse' | 'red' | 'gray-inverse'

interface Status {
  label: string
  color: BadgeColor
}

function StatusBadge({ status }: { status: Status }) {
  return (
    <Badge variant="pill" color={status.color}>
      {status.label}
    </Badge>
  )
}

function toolStatus(tool: SourceTool): Status {
  if (!tool.allowed) return { label: 'Writes not allowed', color: 'red' }
  if (tool.mutating) return { label: 'Can change data', color: 'orange-inverse' }
  return { label: 'Read-only', color: 'gray-inverse' }
}

interface SignInState {
  status: Status
  hint: string
  action: string
  primary: boolean
}

function signInState(source: SourceDetail): SignInState {
  if (source.state === 'connected') {
    return {
      status: { label: 'Connected', color: 'green-inverse' },
      hint: 'Your agents use this connection as you.',
      action: 'Manage your sign-in',
      primary: false,
    }
  }
  if (source.state === 'expired') {
    return {
      status: { label: 'Sign-in expired', color: 'orange-inverse' },
      hint: 'Your agents cannot use this connection until you sign in again.',
      action: 'Sign in again',
      primary: true,
    }
  }
  return {
    status: { label: 'Sign in needed', color: 'orange-inverse' },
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
    cell: (tool) => <StatusBadge status={toolStatus(tool)} />,
  },
]

const SIGN_IN_HREF = '/settings/connections'

export function headerSignIn(
  source: SourceDetail,
): Pick<PageHeaderProps, 'status' | 'primaryAction' | 'secondaryAction'> {
  if (source.scope !== 'per_user') return {}
  const state = signInState(source)
  const status = { label: state.status.label, color: state.status.color }
  if (state.primary) {
    return {
      status,
      primaryAction: (
        <Button asChild>
          <a href={SIGN_IN_HREF}>{state.action}</a>
        </Button>
      ),
    }
  }
  return {
    status,
    secondaryAction: (
      <Button asChild variant="secondary">
        <a href={SIGN_IN_HREF}>{state.action}</a>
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
  const blocked = source.tools.filter((t) => !t.allowed).length
  return [
    { label: 'Tools', value: count },
    { label: 'Can change data', value: writes || 'None' },
    ...(blocked > 0 ? [{ label: 'Writes not allowed', value: blocked }] : []),
  ]
}

export function connectionNotes(source: SourceDetail) {
  if (!source.tools.some((t) => !t.allowed)) return null
  return (
    <Note tone="warn" id="conn-blocked">
      Your agents cannot call a tool marked “Writes not allowed”. It changes data, and an admin has
      not allowed writes for any of your groups.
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

export function asideSections(): DetailSection[] {
  return [
    {
      id: 'conn-access',
      title: 'Access',
      body: (
        <p>
          An admin decides which connections your groups get. Your agents can use this one already.
        </p>
      ),
    },
  ]
}
