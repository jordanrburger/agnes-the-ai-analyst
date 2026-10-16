import { Button } from '@keboola/design'
import { Fragment } from 'react'
import { FeatureCards } from './FeatureCards'
import { Divider, LoginLogo, LoginSplit } from './LoginSplit'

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
          <h1 className="features-title">{instanceName}</h1>
          {operator ? <p className="features-operator">Operated by {operator}</p> : null}
          <p className="features-subtitle">
            One place for your team’s curated data, plugins, skills, and shared memory — so your AI
            agent stops guessing and starts answering.
          </p>
          <FeatureCards hidden={hiddenFeatures} />
        </>
      }
    >
      <LoginLogo svg={logoSvg} />
      <h2>Sign In</h2>
      <p className="login-description">Access your AI data analysis workspace</p>
      {error ? (
        <div className="flash flash-error login-error" role="alert">
          {error}
        </div>
      ) : null}
      {providers.length ? (
        providers.map((provider, index) => (
          <Fragment key={provider.name}>
            {index > 0 ? <Divider /> : null}
            <Button asChild variant={provider.variant} className="btn-block login-provider-btn">
              <a href={provider.url}>{provider.label}</a>
            </Button>
          </Fragment>
        ))
      ) : (
        <p className="login-note">
          No authentication providers are configured. Please set up at least one provider.
        </p>
      )}
    </LoginSplit>
  )
}
