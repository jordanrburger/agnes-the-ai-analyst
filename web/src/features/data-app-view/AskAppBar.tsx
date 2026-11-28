import { ExternalLink, Sparkles } from 'lucide-react'
import { AppLink, Composer } from '../../patterns'
import { IconButton } from '../../patterns/IconButton'
import { askPlaceholder, type AskAvailability } from './askModel'

export interface AskAppBarProps {
  brand: string
  availability: AskAvailability
  value: string
  onChange: (value: string) => void
  onSubmit: (text: string) => void
  busy: boolean
  onStop: () => void
  suggestion?: string | null
  responder?: string | null
  fullChatHref?: string | null
}

export function AskAppBar({
  brand,
  availability,
  value,
  onChange,
  onSubmit,
  busy,
  onStop,
  suggestion = null,
  responder = null,
  fullChatHref = null,
}: AskAppBarProps) {
  const enabled = availability.enabled
  const offered = enabled && value === '' && suggestion ? suggestion : null
  return (
    <div
      className="tw:shrink-0 tw:bg-background tw:px-3 tw:py-3"
      onKeyDownCapture={(event) => {
        if (event.key !== 'Tab' || event.shiftKey || offered === null) return
        event.preventDefault()
        onChange(offered)
      }}
    >
      <div className="tw:mx-auto tw:flex tw:w-full tw:flex-col tw:gap-2">
        {!availability.enabled && (
          <p role="status" className="tw:text-sm tw:text-muted-foreground">
            {availability.reason}{' '}
            {availability.link && (
              <AppLink href={availability.link.href}>{availability.link.label}</AppLink>
            )}
          </p>
        )}
        <Composer
          label={`Ask ${brand} about this app`}
          placeholder={
            enabled
              ? offered !== null
                ? `${offered}  (Tab to use)`
                : askPlaceholder(brand)
              : availability.reason
          }
          value={value}
          onChange={onChange}
          onSubmit={onSubmit}
          busy={busy}
          onStop={onStop}
          disabled={!enabled}
          maxRows={4}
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
          trailing={
            fullChatHref ? (
              <IconButton
                asChild
                label={`Open in ${brand} chat`}
                variant="invisible"
                size="icon-sm"
              >
                <AppLink href={fullChatHref}>
                  <ExternalLink aria-hidden size={16} />
                </AppLink>
              </IconButton>
            ) : undefined
          }
        />
      </div>
    </div>
  )
}
