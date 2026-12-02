import { ButtonInline } from '@keboola/design'
import type { ReactNode } from 'react'
import { AppLink } from '../../../patterns'
import type { FormField } from '../../../patterns/FormPage'
import type { EditorIcon } from '../types'
import type { ToolFix } from './agentTools'
import { menuIcon } from './structure'

export const CONNECTIONS_HREF = '/settings/connections'

function ToolSystemHeader({
  label,
  icon,
  note,
  fixes,
  held,
  muted,
  addBinding,
}: {
  label: string
  icon: EditorIcon | undefined
  note: ReactNode
  fixes: readonly ToolFix[]
  held: readonly string[]
  muted: boolean
  addBinding?: () => void
}) {
  return (
    <div
      role="group"
      aria-label={label}
      aria-disabled={muted || undefined}
      className="tw:flex tw:flex-col tw:gap-1"
    >
      <p
        className={`tw:m-0 tw:flex tw:items-center tw:gap-2 tw:text-sm tw:font-medium ${muted ? 'tw:text-muted-foreground' : ''}`}
      >
        {menuIcon(icon)}
        <span>{label}</span>
      </p>
      {note ? (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          {note}
          {fixes.includes('binding') && addBinding ? (
            <>
              {' '}
              <ButtonInline type="button" onClick={addBinding}>
                Add a binding…
              </ButtonInline>
            </>
          ) : null}
          {fixes.includes('connections') ? (
            <>
              {' '}
              <AppLink href={CONNECTIONS_HREF} external>
                Open Connections
              </AppLink>
            </>
          ) : null}
        </p>
      ) : null}
      {held.length > 0 ? (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          {`Cannot be turned on yet: ${held.join(', ')}.`}
        </p>
      ) : null}
    </div>
  )
}

export function toolSystemField(spec: {
  name: string
  label: string
  icon: EditorIcon | undefined
  note: ReactNode
  fixes: readonly ToolFix[]
  held: readonly string[]
  muted?: boolean
  addBinding?: () => void
}): FormField {
  return {
    kind: 'custom',
    name: spec.name,
    label: spec.label,
    render: () => (
      <ToolSystemHeader
        label={spec.label}
        icon={spec.icon}
        note={spec.note}
        fixes={spec.fixes}
        held={spec.held}
        muted={spec.muted === true}
        addBinding={spec.addBinding}
      />
    ),
  }
}
