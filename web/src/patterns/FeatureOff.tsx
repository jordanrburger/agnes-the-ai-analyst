import { Button } from '@keboola/design'
import { ToggleLeftIcon } from '@keboola/design/icons'
import { AppLink } from './AppLink'
import { StateView } from './StateView'

export interface FeatureOffProps {
  name: string
  what: string
  settingHref?: string | null
  askHref?: string | null
}

export function FeatureOff({ name, what, settingHref, askHref }: FeatureOffProps) {
  const action = settingHref ? (
    <Button asChild variant="primary">
      <a href={settingHref}>Turn on</a>
    </Button>
  ) : askHref ? (
    <Button asChild variant="secondary">
      <AppLink href={askHref}>Ask an admin</AppLink>
    </Button>
  ) : undefined
  const after = settingHref
    ? 'You can turn it on in Instance settings.'
    : askHref
      ? 'An admin can turn it on for everyone.'
      : 'An admin can turn it on in Instance settings.'
  return (
    <div className="feature-off">
      <StateView
        state="empty"
        size="page"
        icon={<ToggleLeftIcon aria-hidden />}
        titleAs="h1"
        title={`${name} isn’t turned on here`}
        message={`${what} ${after}`}
        action={action}
      />
    </div>
  )
}
