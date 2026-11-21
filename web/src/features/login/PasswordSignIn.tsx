import { Button } from '@keboola/design'
import { useState } from 'react'
import { AppLink } from '../../patterns/AppLink'
import { SignInDivider } from '../../patterns/SignInPage'
import { GoogleIcon } from './GoogleIcon'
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
  mode,
  next,
  csrfToken,
  googleUrl,
}: {
  mode: PasswordMode
  next: string
  csrfToken: string
  googleUrl: string | null
}) {
  const [email, setEmail] = useState('')
  return mode === 'signup' ? (
    <RequestAccessForm email={email} onEmailChange={setEmail} />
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

export function passwordFootnote(mode: PasswordMode) {
  return mode === 'signup' ? (
    <>
      Already have a password? <AppLink href="/login/password">Sign in</AppLink>
    </>
  ) : (
    <>
      First time here? <AppLink href="/login/password?tab=signup">Request access</AppLink>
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

function RequestAccessForm({ email, onEmailChange }: EmailProps) {
  const { form, formProps } = useNativeForm({
    action: '/auth/password/setup/request',
    label: 'Request access',
    defaultValues: { email },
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
        <Button type="submit" variant="primary" size="large" block>
          Send setup link
        </Button>
      </form.FormBody>
    </form.AppForm>
  )
}
