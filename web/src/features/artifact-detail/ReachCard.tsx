import { Button } from '@keboola/design'
import { AppLink, Note } from '../../patterns'
import type { PageContext } from './api'
import { TEXT_LINK } from '../../patterns/textLink'

export interface ReachCardProps {
  reach: PageContext['reach']
  isPageAdmin: boolean
  canShare: boolean
  canChangeData: boolean
  onShare?: () => void
  hideAudience?: boolean
}

const KEY = 'tw:m-0 tw:text-xs tw:font-semibold tw:uppercase tw:text-muted-foreground'

export function ReachCard({
  reach,
  isPageAdmin,
  canShare,
  canChangeData,
  onShare,
  hideAudience = false,
}: ReachCardProps) {
  const problems = reach.checks.filter((check) => check.tone !== 'ok')
  const fine = reach.checks.filter((check) => check.tone === 'ok')
  return (
    <div className="tw:flex tw:flex-col tw:gap-3 tw:text-sm">
      {!hideAudience && (
        <div>
          <p className={KEY}>Who can open it</p>
          <p className="tw:m-0 tw:font-semibold">{reach.who.text}</p>
          {reach.who.detail && (
            <p className="tw:m-0 tw:text-muted-foreground">{reach.who.detail}</p>
          )}
          {canShare &&
            (onShare ? (
              <Button variant="inline" onClick={onShare}>
                Change sharing
              </Button>
            ) : (
              <AppLink href="#pd-access">Change sharing</AppLink>
            ))}
        </div>
      )}
      <div>
        <p className={KEY}>Live data</p>
        <p className="tw:m-0">{reach.data.text}</p>
        {isPageAdmin && reach.data.account_id && (
          <AppLink
            href={`/admin/users/${encodeURIComponent(reach.data.account_id)}`}
            className={TEXT_LINK}
          >
            {reach.data.account_name ?? reach.data.account_id}
          </AppLink>
        )}
        {canChangeData && <AppLink href="#pd-data">Change data</AppLink>}
      </div>
      {reach.checks.length > 0 && (
        <div className="tw:flex tw:flex-col tw:gap-2">
          <p className={KEY}>Check</p>
          {problems.length > 0 && (
            <Note
              role="status"
              items={problems.map((check, index) => ({
                id: `reach-check-${index}`,
                tone: check.tone === 'danger' ? 'danger' : 'warn',
                title: check.text,
              }))}
            />
          )}
          {fine.map((check) => (
            <p key={check.text} className="tw:m-0 tw:text-muted-foreground">
              {check.text}
            </p>
          ))}
        </div>
      )}
      {!hideAudience && reach.password_badge && <p className="tw:m-0">{reach.password_badge}</p>}
      {!hideAudience && reach.password_inert_note && (
        <p className="tw:m-0 tw:text-muted-foreground">{reach.password_inert_note}</p>
      )}
    </div>
  )
}
