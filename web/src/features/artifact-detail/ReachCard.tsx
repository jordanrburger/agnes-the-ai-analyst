import { Link } from '@keboola/design'
import { AppLink, Note } from '../../patterns'
import type { PageContext } from './api'

export interface ReachCardProps {
  reach: PageContext['reach']
  canChangeSharing: boolean
  canChangeData: boolean
  isPageAdmin: boolean
}

export function ReachCard({ reach, canChangeSharing, canChangeData, isPageAdmin }: ReachCardProps) {
  const problems = reach.checks.filter((check) => check.tone !== 'ok')
  const fine = reach.checks.filter((check) => check.tone === 'ok')
  return (
    <div className="tw:flex tw:flex-col tw:gap-3 tw:text-sm">
      <div>
        <p className="tw:m-0 tw:text-xs tw:font-semibold tw:text-muted-foreground">
          Who can open it
        </p>
        <p className="tw:m-0 tw:font-semibold">{reach.who.text}</p>
        {reach.who.detail && <p className="tw:m-0 tw:text-muted-foreground">{reach.who.detail}</p>}
        {canChangeSharing && <AppLink href="#pd-access">Change sharing</AppLink>}
      </div>
      <div>
        <p className="tw:m-0 tw:text-xs tw:font-semibold tw:text-muted-foreground">Live data</p>
        <p className="tw:m-0">{reach.data.text}</p>
        {isPageAdmin && reach.data.account_id && (
          <Link href={`/admin/users/${encodeURIComponent(reach.data.account_id)}`}>
            {reach.data.account_name ?? reach.data.account_id}
          </Link>
        )}
        {canChangeData && <AppLink href="#pd-data">Change data</AppLink>}
      </div>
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
      {reach.password_badge && <p className="tw:m-0">{reach.password_badge}</p>}
      {reach.password_inert_note && (
        <p className="tw:m-0 tw:text-muted-foreground">{reach.password_inert_note}</p>
      )}
    </div>
  )
}
