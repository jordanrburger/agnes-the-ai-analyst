import { ContextChip } from '@keboola/design'
import { Sparkles } from 'lucide-react'
import type { Ref } from 'react'
import { AppLink, chatColumn, Composer, type ComposerHandle } from '../../patterns'
import type { AskContext } from '../../patterns/askContext'
import {
  askPlaceholder,
  QUESTIONS_PLACEHOLDER,
  WAITING_PLACEHOLDER,
  type AskAvailability,
  type Waiting,
} from './askModel'

export interface AskAppBarProps {
  brand: string
  availability: AskAvailability
  value: string
  onChange: (value: string) => void
  onSubmit: (text: string) => void
  busy: boolean
  onStop: () => void
  responder?: string | null
  context?: AskContext | null
  composerRef?: Ref<ComposerHandle>
  waiting?: Waiting
  typeable?: boolean
}

export function AskAppBar({
  brand,
  availability,
  value,
  onChange,
  onSubmit,
  busy,
  onStop,
  responder = null,
  context = null,
  composerRef,
  waiting = null,
  typeable = true,
}: AskAppBarProps) {
  const enabled = availability.enabled
  return (
    <div className="tw:shrink-0 tw:bg-background tw:px-3 tw:py-3">
      <div className="tw:mx-auto tw:flex tw:w-full tw:flex-col tw:gap-2" style={chatColumn}>
        {!availability.enabled && (
          <p role="status" className="tw:text-sm tw:text-muted-foreground">
            {availability.reason}{' '}
            {availability.link && (
              <AppLink href={availability.link.href}>{availability.link.label}</AppLink>
            )}
          </p>
        )}
        <Composer
          ref={composerRef}
          label={`Ask ${brand} about this app`}
          placeholder={
            !enabled
              ? availability.reason
              : waiting === 'question' && !typeable
                ? QUESTIONS_PLACEHOLDER
                : waiting
                  ? WAITING_PLACEHOLDER[waiting]
                  : askPlaceholder(brand, context?.label)
          }
          value={value}
          onChange={onChange}
          onSubmit={onSubmit}
          busy={busy}
          onStop={onStop}
          disabled={!enabled}
          maxRows={4}
          above={
            enabled && context && value.trim() !== '' ? (
              <ContextChip label={`About ${context.label}`} />
            ) : undefined
          }
          tools={
            responder ? (
              <span
                title={`Responded by ${responder}`}
                className="tw:inline-flex tw:shrink-0 tw:items-center tw:gap-1 tw:self-center tw:rounded-md tw:bg-muted tw:px-1.5 tw:py-0.5 tw:text-xs tw:text-muted-foreground"
              >
                <Sparkles aria-hidden size={12} />
                {responder}
              </span>
            ) : undefined
          }
        />
      </div>
    </div>
  )
}
