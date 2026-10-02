import { Badge } from '@keboola/design'
import { FactList, IndexBody, RowActions, type Column, type DetailSection } from '../../patterns'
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
  text: string
  action: string
  tone?: 'primary'
}

function signInState(source: SourceDetail): SignInState {
  if (source.state === 'connected') {
    return {
      status: { label: 'Connected', color: 'green-inverse' },
      text: 'Your agents use this connection as you.',
      action: 'Manage your sign-in',
    }
  }
  if (source.state === 'expired') {
    return {
      status: { label: 'Sign-in expired', color: 'orange-inverse' },
      text: 'Your agents cannot use this connection until you sign in again.',
      action: 'Sign in again',
      tone: 'primary',
    }
  }
  return {
    status: { label: 'Sign in needed', color: 'orange-inverse' },
    text: 'Your agents cannot use this connection until you sign in.',
    action: 'Sign in',
    tone: 'primary',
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

function signInSection(source: SourceDetail): DetailSection {
  const state = signInState(source)
  return {
    id: 'conn-signin',
    title: 'Your sign-in',
    meta: <StatusBadge status={state.status} />,
    actions: (
      <RowActions actions={[{ label: state.action, href: '/me/connections', tone: state.tone }]} />
    ),
    body: <p>{state.text}</p>,
  }
}

export function mainSections(source: SourceDetail): DetailSection[] {
  const blocked = source.tools.filter((t) => !t.allowed).length
  const tools: DetailSection = {
    id: 'conn-tools',
    title: 'Tools',
    body: (
      <IndexBody
        columns={TOOL_COLUMNS}
        rows={source.tools}
        rowKey={(tool) => tool.name}
        state={source.tools.length > 0 ? 'ready' : 'empty'}
        messages={{ loading: 'Loading tools…', empty: 'This connection offers no tools.' }}
      />
    ),
    footer:
      blocked > 0
        ? 'Your agents cannot call a tool marked “Writes not allowed”. It changes data, and an admin has not allowed writes for any of your groups.'
        : undefined,
  }
  return source.scope === 'per_user' ? [signInSection(source), tools] : [tools]
}

export function asideSections(source: SourceDetail): DetailSection[] {
  const personal = source.scope === 'per_user'
  const count = source.tools.filter((t) => t.allowed).length
  const writes = source.tools.filter((t) => t.allowed && t.mutating).length
  const blocked = source.tools.filter((t) => !t.allowed).length
  return [
    {
      id: 'conn-facts',
      title: 'Facts',
      body: (
        <FactList
          facts={[
            { label: 'Sign-in', value: personal ? 'Your own' : 'Shared by your workspace' },
            { label: 'Tools', value: count },
            { label: 'Can change data', value: writes || 'None' },
            ...(blocked > 0 ? [{ label: 'Writes not allowed', value: blocked }] : []),
          ]}
        />
      ),
    },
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
