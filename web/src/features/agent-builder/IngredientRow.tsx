import { Badge, Button, Skeleton } from '@keboola/design'
import type { ComponentProps, ReactNode } from 'react'
import { StatusMark } from '../../patterns'
import { BuilderItem } from '../../patterns/BuilderShell'
import { signInStatus } from '../../patterns/statusWords'

type BadgeColor = ComponentProps<typeof Badge>['color']

export interface IngredientRowProps {
  name: ReactNode
  kind?: { label: string; color: BadgeColor }
  state?: string
  meta?: string[]
  children?: ReactNode
  action?: ReactNode
}

function StateMark({ state }: { state: string }) {
  if (state === 'Loading')
    return <Skeleton className="tw:h-3 tw:w-16" aria-label="Checking" />
  if (state === 'Sign in needed' || state === 'Sign-in expired') {
    const sign = signInStatus(state === 'Sign in needed' ? 'needed' : 'expired')
    return (
      <Badge variant="pill" color={sign.color}>
        {sign.label}
      </Badge>
    )
  }
  if (state === 'Works') return <StatusMark tone="ready" label="Works" />
  return <StatusMark tone="unavailable" label={state} />
}

export function IngredientRow({ name, kind, state, meta, children, action }: IngredientRowProps) {
  return (
    <BuilderItem
      title={
        <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-2">
          <span>{name}</span>
          {kind && (
            <Badge variant="pill" color={kind.color}>
              {kind.label}
            </Badge>
          )}
          {state && <StateMark state={state} />}
          {meta?.map((entry) => (
            <span key={entry} className="tw:text-xs tw:font-normal tw:text-muted-foreground">
              {entry}
            </span>
          ))}
        </span>
      }
      actions={action}
    >
      {children}
    </BuilderItem>
  )
}

export function RowText({ children, warn = false }: { children: ReactNode; warn?: boolean }) {
  return (
    <p
      className={`tw:m-0 tw:text-sm ${warn ? 'tw:text-warning' : 'tw:text-muted-foreground'}`}
    >
      {children}
    </p>
  )
}

export function RemoveButton({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <Button variant="secondary" size="small" aria-label={`Remove ${label}`} onClick={onClick}>
      Remove
    </Button>
  )
}

export function ToggleButton({
  on,
  onLabel,
  offLabel,
  name,
  disabled,
  onClick,
}: {
  on: boolean
  onLabel: string
  offLabel: string
  name: string
  disabled?: boolean
  onClick: () => void
}) {
  return (
    <Button
      variant={on ? 'primary' : 'secondary'}
      size="small"
      aria-pressed={on}
      aria-label={`${on ? onLabel : offLabel}: ${name}`}
      disabled={disabled}
      onClick={onClick}
    >
      {on ? onLabel : offLabel}
    </Button>
  )
}
