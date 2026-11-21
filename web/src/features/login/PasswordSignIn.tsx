import { Button, setSubmitError, useAppForm } from '@keboola/design'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { AppLink } from '../../patterns/AppLink'
import { SignInDivider } from '../../patterns/SignInPage'
import { follow, passwordApi } from '../password/api'
import { GoogleIcon } from './GoogleIcon'
import type { PasswordOutcomeMessage } from './passwordForms'
import { requiredText, useNativeForm } from './useNativeForm'

export type PasswordMode = 'signin' | 'signup'

export function passwordMode(tab: string | undefined): PasswordMode {
  return tab === 'signup' ? 'signup' : 'signin'
}

export function passwordHead(mode: PasswordMode, brand: string) {
  return mode === 'signup'
    ? {
        title: 'Request access',
        description:
          "Enter your work email and we'll send you a link to set your password. An administrator has to invite you first.",
      }
    : { title: 'Sign in with password', description: `Use your ${brand} email and password.` }
}

export function PasswordSignIn({
  api,
  mode,
  next,
  csrfToken,
  googleUrl,
  onRequested,
}: {
  api: ApiClient
  mode: PasswordMode
  next: string
  csrfToken: string
  googleUrl: string | null
  onRequested: (outcome: PasswordOutcomeMessage | null) => void
}) {
  const [email, setEmail] = useState('')
  return mode === 'signup' ? (
    <RequestAccessForm api={api} email={email} onEmailChange={setEmail} onRequested={onRequested} />
  ) : (
    <>
      <SignInForm next={next} csrfToken={csrfToken} email={email} onEmailChange={setEmail} />
      {googleUrl ? (
        <>
          <SignInDivider />
          <Button asChild block size="large" variant="secondary">
            <AppLink href={googleUrl}>
              <GoogleIcon size={18} />
              Continue with Google
            </AppLink>
          </Button>
        </>
      ) : null}
    </>
  )
}

export function passwordPageHref(next: string, mode: PasswordMode) {
  const params = new URLSearchParams()
  if (mode === 'signup') params.set('tab', 'signup')
  if (next) params.set('next', next)
  const query = params.toString()
  return query ? `/login/password?${query}` : '/login/password'
}

export function passwordFootnote(mode: PasswordMode, next: string) {
  return mode === 'signup' ? (
    <>
      Already have a password? <AppLink href={passwordPageHref(next, 'signin')}>Sign in</AppLink>
    </>
  ) : (
    <>
      First time here? <AppLink href={passwordPageHref(next, 'signup')}>Request access</AppLink>
    </>
  )
}

type EmailProps = { email: string; onEmailChange: (email: string) => void }

function SignInForm({
  next,
  csrfToken,
  email,
  onEmailChange,
}: EmailProps & { next: string; csrfToken: string }) {
  const { form, formProps } = useNativeForm({
    action: '/auth/password/login/web',
    label: 'Sign in',
    defaultValues: { email, password: '' },
    values: { next, csrf_token: csrfToken },
  })
  return (
    <form.AppForm>
      <form.FormBody {...formProps}>
        <form.AppField
          name="email"
          validators={{ onSubmit: requiredText('Enter your email address') }}
          listeners={{ onChange: ({ value }) => onEmailChange(value) }}
        >
          {(field) => (
            <field.TextField
              label="Email address"
              type="email"
              placeholder="you@company.com"
              autoComplete="username"
              autoFocus
            />
          )}
        </form.AppField>
        <form.AppField
          name="password"
          validators={{ onSubmit: requiredText('Enter your password') }}
        >
          {(field) => (
            <field.PasswordField
              label="Password"
              autoComplete="current-password"
              allowPasswordToggle
              passwordToggleLabel="Password"
              action={<AppLink href="/auth/password/reset">Forgot password?</AppLink>}
            />
          )}
        </form.AppField>
        <Button type="submit" variant="primary" size="large" block>
          Sign in
        </Button>
      </form.FormBody>
    </form.AppForm>
  )
}

function RequestAccessForm({
  api,
  email,
  onEmailChange,
  onRequested,
}: EmailProps & {
  api: ApiClient
  onRequested: (outcome: PasswordOutcomeMessage | null) => void
}) {
  const client = useMemo(() => passwordApi(api), [api])
  const form = useAppForm({
    defaultValues: { email },
    canSubmitWhenInvalid: true,
    onSubmit: async ({ value, formApi }) => {
      try {
        onRequested(follow(await client.requestSetup(value.email)))
      } catch (err) {
        setSubmitError(formApi, humanError(err))
      }
    },
  })
  return (
    <form.AppForm>
      <form.FormBody aria-label="Request access" className="tw:w-full">
        <form.AppField
          name="email"
          validators={{ onSubmit: requiredText('Enter your email address') }}
          listeners={{ onChange: ({ value }) => onEmailChange(value) }}
        >
          {(field) => (
            <field.TextField
              label="Email address"
              type="email"
              placeholder="you@company.com"
              autoComplete="username"
              autoFocus
            />
          )}
        </form.AppField>
        <form.SubmitErrorAlert />
        <form.SubmitButton variant="primary" size="large" block>
          Send setup link
        </form.SubmitButton>
      </form.FormBody>
    </form.AppForm>
  )
}
