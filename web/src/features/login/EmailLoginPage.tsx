import { AppLink } from '../../patterns/AppLink'
import { Alert, Button, Link, useAppForm } from '@keboola/design'
import { Link as RouterLink } from '@tanstack/react-router'
import { Fragment, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import { type MagicLinkSent, sendMagicLink } from './emailLink'
import { Divider, FeaturesSubtitle, FeaturesTitle, LoginHeading, LoginSplit } from './LoginSplit'
import { requiredText } from './useNativeForm'

export interface EmailLoginPageProps {
  api: ApiClient
  instanceName: string
  next: string
  allowedDomains: readonly string[]
  sent: boolean
}

export function EmailLoginPage({
  api,
  instanceName,
  next,
  allowedDomains,
  sent,
}: EmailLoginPageProps) {
  const [result, setResult] = useState<MagicLinkSent | null>(null)
  const [error, setError] = useState<string | null>(null)
  const form = useAppForm({
    defaultValues: { email: '' },
    onSubmit: async ({ value }) => {
      setError(null)
      try {
        const outcome = await sendMagicLink(api, { email: value.email, next })
        if ('redirect' in outcome) window.location.assign(outcome.redirect)
        else setResult(outcome.sent)
      } catch (err) {
        setError(
          err instanceof ApiError ? err.message : 'The sign-in link could not be sent. Try again.',
        )
      }
    },
  })
  return (
    <LoginSplit
      features={
        <>
          <FeaturesTitle>{instanceName}</FeaturesTitle>
          {result || sent ? null : (
            <FeaturesSubtitle>
              Enter your email address and we'll send you a sign-in link.
            </FeaturesSubtitle>
          )}
        </>
      }
    >
      {result || sent ? (
        <MagicLinkSentCard result={result} onRetry={() => setResult(null)} />
      ) : (
        <>
          <LoginHeading
            title="Sign In with Email"
            description="We'll send a magic link to your email. Click it to sign in — no password needed."
          />
          {error ? (
            <Alert variant="error" role="alert" className="tw:text-left">
              {error}
            </Alert>
          ) : null}
          <form.AppForm>
            <form.FormBody aria-label="Send sign-in link" className="tw:w-full">
              <form.AppField
                name="email"
                validators={{ onSubmit: requiredText('Enter your email address') }}
              >
                {(field) => (
                  <field.TextField
                    label="Email Address"
                    type="email"
                    placeholder={`you@${allowedDomains[0] ?? 'company.com'}`}
                    autoComplete="username"
                    autoFocus
                  />
                )}
              </form.AppField>
              <Button type="submit" variant="primary" block>
                Send Sign-In Link
              </Button>
            </form.FormBody>
          </form.AppForm>
          {allowedDomains.length ? (
            <p className="tw:text-sm tw:text-muted-foreground">
              For{' '}
              {allowedDomains.map((domain, index) => (
                <Fragment key={domain}>
                  {index > 0 ? ', ' : null}
                  <strong>@{domain}</strong>
                </Fragment>
              ))}{' '}
              email addresses.
            </p>
          ) : null}
          <Divider />
          <Button asChild block variant="secondary">
            <AppLink href="/login">Back to Login</AppLink>
          </Button>
        </>
      )}
    </LoginSplit>
  )
}

function MagicLinkSentCard({
  result,
  onRetry,
}: {
  result: MagicLinkSent | null
  onRetry: () => void
}) {
  const retry = result ? (
    <Button block variant="secondary" onClick={onRetry}>
      Try a different email
    </Button>
  ) : (
    <Button asChild block variant="secondary">
      <RouterLink to="/login/email">Try a different email</RouterLink>
    </Button>
  )
  if (result?.console_mode && result.magic_url) {
    return (
      <>
        <LoginHeading
          title="Development Mode"
          description="No SMTP server is configured. Use the link below to sign in."
        />
        <Alert variant="info" className="tw:text-left tw:break-all">
          <p className="tw:text-sm">
            Magic link for <strong>{result.email}</strong>:
          </p>
          <Link href={result.magic_url}>{result.magic_url}</Link>
        </Alert>
        <p className="tw:text-sm tw:text-muted-foreground">
          To enable email delivery, configure the SMTP settings: <code>SMTP_HOST</code>,{' '}
          <code>SMTP_PORT</code>, <code>SMTP_USER</code>, <code>SMTP_PASSWORD</code>.
        </p>
        <Divider />
        {retry}
      </>
    )
  }
  return (
    <>
      <LoginHeading
        title="Check Your Email"
        description={
          result ? (
            <>
              We sent a sign-in link to <strong>{result.email}</strong>.
            </>
          ) : (
            'If this email is registered, we sent it a sign-in link.'
          )
        }
      />
      <p className="tw:text-sm tw:text-muted-foreground">
        Click the link in the email to sign in.
        {result ? ` The link expires in ${result.expires_minutes} minutes.` : null}
      </p>
      <p className="tw:text-sm tw:text-muted-foreground">Don't see it? Check your spam folder.</p>
      <Divider />
      {retry}
    </>
  )
}
