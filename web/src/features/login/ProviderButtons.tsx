import { Button } from '@keboola/design'
import { AppLink } from '../../patterns/AppLink'
import { SignInDivider, SignInNote } from '../../patterns/SignInPage'
import { ProviderIcon } from './ProviderIcon'

export type LoginProvider = {
  name: string
  label: string
  url: string
  variant: 'primary' | 'secondary'
}

function ProviderButton({ provider }: { provider: LoginProvider }) {
  return (
    <Button asChild block size="large" variant={provider.variant}>
      <AppLink href={provider.url}>
        <ProviderIcon name={provider.name} onAccent={provider.variant === 'primary'} />
        {provider.label}
      </AppLink>
    </Button>
  )
}

export function ProviderButtons({ providers }: { providers: readonly LoginProvider[] }) {
  if (!providers.length) {
    return (
      <SignInNote>
        No sign-in method is set up on this server yet. An administrator needs to turn on at least
        one.
      </SignInNote>
    )
  }
  const primary = providers.filter((provider) => provider.variant === 'primary')
  const secondary = providers.filter((provider) => provider.variant !== 'primary')
  return (
    <>
      {primary.map((provider) => (
        <ProviderButton key={provider.name} provider={provider} />
      ))}
      {primary.length && secondary.length ? <SignInDivider /> : null}
      {secondary.map((provider) => (
        <ProviderButton key={provider.name} provider={provider} />
      ))}
    </>
  )
}
