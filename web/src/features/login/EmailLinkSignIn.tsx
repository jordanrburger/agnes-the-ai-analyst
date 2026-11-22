import { Alert, Button, setSubmitError, useAppForm } from '@keboola/design'
import { Link as RouterLink } from '@tanstack/react-router'
import { Fragment, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { AppLink } from '../../patterns/AppLink'
import { SignInBackLink, SignInDivider, SignInNote } from '../../patterns/SignInPage'
import { type MagicLinkSent, sendMagicLink } from './emailLink'
import { requiredText } from './useNativeForm'

export function magicLinkHead(
  result: MagicLinkSent | null,
  sent: boolean,
  brand: string,
): { title: string; description: ReactNode } {
  if (result?.console_mode && result.magic_url) {
    return {
      title: 'Development mode',
      description: 'No mail server is set up. Use the link below to sign in.',
    }
  }
  if (result || sent) {
    return {
      title: 'Check your email',
      description: result ? (
        <>
          We sent a sign-in link to <strong>{result.email}</strong>.
        </>
      ) : (
        'If this email is registered, we sent it a sign-in link.'
      ),
    }
  }
  return {
    title: 'Sign in with email',
    description: `We'll email you a link that signs you in to ${brand}. No password needed.`,
  }
}

export function EmailLinkForm({
  api,
  next,
  allowedDomains,
  onSent,
  otherWays = true,
}: {
  api: ApiClient
  next: string
  allowedDomains: readonly string[]
  onSent: (result: MagicLinkSent) => void
  otherWays?: boolean
}) {
  const form = useAppForm({
    defaultValues: { email: '' },
    canSubmitWhenInvalid: true,
    onSubmit: async ({ value, formApi }) => {
      try {
        const outcome = await sendMagicLink(api, { email: value.email, next })
        if ('redirect' in outcome) window.location.assign(outcome.redirect)
        else onSent(outcome.sent)
      } catch (err) {
        setSubmitError(formApi, humanError(err))
      }
    },
  })
  return (
    <>
      <form.AppForm>
        <form.FormBody aria-label="Send sign-in link" className="tw:w-full">
          <form.AppField
            name="email"
            validators={{ onSubmit: requiredText('Enter your email address') }}
          >
            {(field) => (
              <field.TextField
                label="Email address"
                type="email"
                placeholder={`you@${allowedDomains[0] ?? 'company.com'}`}
                autoComplete="username"
                autoFocus
              />
            )}
          </form.AppField>
          <form.SubmitErrorAlert />
          <form.SubmitButton variant="primary" size="large" block>
            Send sign-in link
          </form.SubmitButton>
        </form.FormBody>
      </form.AppForm>
      {allowedDomains.length ? (
        <SignInNote>
          For{' '}
          {allowedDomains.map((domain, index) => (
            <Fragment key={domain}>
              {index > 0 ? ', ' : null}
              <strong>@{domain}</strong>
            </Fragment>
          ))}{' '}
          email addresses.
        </SignInNote>
      ) : null}
      {otherWays ? (
        <>
          <SignInDivider />
          <SignInBackLink href="/login">Other ways to sign in</SignInBackLink>
        </>
      ) : null}
    </>
  )
}

export function MagicLinkSentBody({
  result,
  onRetry,
}: {
  result: MagicLinkSent | null
  onRetry: () => void
}) {
  const retry = result ? (
    <Button block size="large" variant="secondary" onClick={onRetry}>
      Try a different email
    </Button>
  ) : (
    <Button asChild block size="large" variant="secondary">
      <RouterLink to="/login/email">Try a different email</RouterLink>
    </Button>
  )
  if (result?.console_mode && result.magic_url) {
    return (
      <>
        <Alert variant="info" className="tw:break-all">
          <p className="tw:text-sm">
            Magic link for <strong>{result.email}</strong>:
          </p>
          <AppLink href={result.magic_url}>{result.magic_url}</AppLink>
        </Alert>
        <SignInNote>Ask an administrator to set up email delivery.</SignInNote>
        {retry}
      </>
    )
  }
  return (
    <>
      <SignInNote>
        Click the link in the email to sign in.
        {result ? ` The link expires in ${result.expires_minutes} minutes.` : null} Don't see it?
        Check your spam folder.
      </SignInNote>
      {retry}
    </>
  )
}
