import { AppLink } from '../../patterns/AppLink'
import { Alert, Button } from '@keboola/design'
import { Fragment } from 'react'
import { FeatureCards } from './FeatureCards'
import {
  Divider,
  FeaturesSubtitle,
  FeaturesTitle,
  LoginHeading,
  LoginLogo,
  LoginSplit,
} from './LoginSplit'

export type LoginProvider = {
  name: string
  label: string
  url: string
  variant: 'primary' | 'secondary'
}

export interface LoginPageProps {
  instanceName: string
  operator: string
  logoSvg: string
  hiddenFeatures: readonly string[]
  providers: readonly LoginProvider[]
  error: string | null
}

export function LoginPage({
  instanceName,
  operator,
  logoSvg,
  hiddenFeatures,
  providers,
  error,
}: LoginPageProps) {
  return (
    <LoginSplit
      features={
        <>
          <FeaturesTitle>{instanceName}</FeaturesTitle>
          {operator ? <p className="tw:text-sm tw:opacity-70">Operated by {operator}</p> : null}
          <FeaturesSubtitle>
            One place for your team’s curated data, plugins, skills, and shared memory — so your AI
            agent stops guessing and starts answering.
          </FeaturesSubtitle>
          <FeatureCards hidden={hiddenFeatures} />
        </>
      }
    >
      <LoginLogo svg={logoSvg} />
      <LoginHeading title="Sign In" description="Access your AI data analysis workspace" />
      {error ? (
        <Alert variant="error" role="alert" className="tw:text-left">
          {error}
        </Alert>
      ) : null}
      {providers.length ? (
        providers.map((provider, index) => (
          <Fragment key={provider.name}>
            {index > 0 ? <Divider /> : null}
            <Button asChild block variant={provider.variant}>
              <AppLink href={provider.url}>{provider.label}</AppLink>
            </Button>
          </Fragment>
        ))
      ) : (
        <p className="tw:text-sm tw:text-muted-foreground">
          No authentication providers are configured. Please set up at least one provider.
        </p>
      )}
    </LoginSplit>
  )
}
