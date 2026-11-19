import { AppLink, Composer } from '../../patterns'
import { askPlaceholder, type AskAvailability } from './askModel'

export interface AskAppBarProps {
  brand: string
  availability: AskAvailability
  value: string
  onChange: (value: string) => void
  onSubmit: (text: string) => void
  busy: boolean
  onStop: () => void
}

export function AskAppBar({
  brand,
  availability,
  value,
  onChange,
  onSubmit,
  busy,
  onStop,
}: AskAppBarProps) {
  const enabled = availability.enabled
  return (
    <div className="tw:flex-none tw:border-t tw:bg-background tw:px-4 tw:py-3">
      <div className="tw:mx-auto tw:flex tw:w-full tw:max-w-3xl tw:flex-col tw:gap-2">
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
          placeholder={enabled ? askPlaceholder(brand) : availability.reason}
          value={value}
          onChange={onChange}
          onSubmit={onSubmit}
          busy={busy}
          onStop={onStop}
          disabled={!enabled}
          maxRows={4}
        />
      </div>
    </div>
  )
}
