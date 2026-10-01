import type { ReactNode } from 'react'
import { KindGlyph, type DetailSection } from '../../patterns'
import type { SourceDetail, SourceTool } from './types'

type Tone = 'ok' | 'warn' | 'danger' | 'neutral'

function Status({ label, tone }: { label: string; tone: Tone }) {
  return <span className={`conn-status conn-status--${tone}`}>{label}</span>
}

function toolStatus(tool: SourceTool): { label: string; tone: Tone } {
  if (!tool.allowed) return { label: 'Writes not allowed', tone: 'danger' }
  if (tool.mutating) return { label: 'Can change data', tone: 'warn' }
  return { label: 'Read-only', tone: 'neutral' }
}

function ToolRow({ tool }: { tool: SourceTool }) {
  const { label, tone } = toolStatus(tool)
  return (
    <li className="conn-tool">
      <span className="conn-tool__glyph" aria-hidden="true">
        <KindGlyph kind="connection" />
      </span>
      <span className="conn-tool__text">
        <span className="conn-tool__name">{tool.name}</span>
        {tool.description && <span className="conn-tool__desc">{tool.description}</span>}
      </span>
      <Status label={label} tone={tone} />
    </li>
  )
}

function SignIn({ source }: { source: SourceDetail }) {
  if (source.state === 'connected') {
    return (
      <div className="conn-signin">
        <Status label="Connected" tone="ok" />
        <p className="conn-signin__text">Your agents use this connection as you.</p>
        <a className="btn btn-secondary" href="/me/connections">
          Manage your sign-in
        </a>
      </div>
    )
  }
  if (source.state === 'expired') {
    return (
      <div className="conn-signin">
        <Status label="Sign-in expired" tone="warn" />
        <p className="conn-signin__text">
          Your agents cannot use this connection until you sign in again.
        </p>
        <a className="btn btn-primary" href="/me/connections">
          Sign in again
        </a>
      </div>
    )
  }
  return (
    <div className="conn-signin">
      <Status label="Sign in needed" tone="warn" />
      <p className="conn-signin__text">Your agents cannot use this connection until you sign in.</p>
      <a className="btn btn-primary" href="/me/connections">
        Sign in
      </a>
    </div>
  )
}

export function mainSections(source: SourceDetail): DetailSection[] {
  const personal = source.scope === 'per_user'
  const blocked = source.tools.filter((t) => !t.allowed).length
  const sections: DetailSection[] = []
  if (personal) {
    sections.push({
      id: 'conn-signin',
      title: 'Your sign-in',
      body: <SignIn source={source} />,
    })
  }
  sections.push({
    id: 'conn-tools',
    title: 'Tools',
    body: (
      <>
        <ul className="conn-tools">
          {source.tools.map((tool) => (
            <ToolRow key={tool.name} tool={tool} />
          ))}
        </ul>
        {blocked > 0 && (
          <p className="conn-note">
            Your agents cannot call a tool marked “Writes not allowed”. It changes data, and an
            admin has not allowed writes for any of your groups.
          </p>
        )}
      </>
    ),
  })
  return sections
}

function Fact({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="conn-fact">
      <span className="conn-fact__k">{label}</span>
      <span className="conn-fact__v">{value}</span>
    </div>
  )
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
        <div className="conn-facts">
          <Fact label="Sign-in" value={personal ? 'Your own' : 'Shared by your workspace'} />
          <Fact label="Tools" value={count} />
          <Fact label="Can change data" value={writes || 'None'} />
          {blocked > 0 && <Fact label="Writes not allowed" value={blocked} />}
        </div>
      ),
    },
    {
      id: 'conn-access',
      title: 'Access',
      body: (
        <p className="conn-note">
          An admin decides which connections your groups get. Your agents can use this one already.
        </p>
      ),
    },
  ]
}
