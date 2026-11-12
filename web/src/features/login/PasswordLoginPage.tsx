import { AppLink } from '../../patterns/AppLink'
import { Alert, AuthLayout, Button, Link } from '@keboola/design'
import { useState } from 'react'
import { UrlTabs } from '../../patterns'
import { GoogleIcon } from './GoogleIcon'
import { Divider, LoginCard, LoginHeading } from './LoginSplit'
import { requiredText, useNativeForm } from './useNativeForm'

export interface PasswordLoginPageProps {
  instanceName: string
  next: string
  googleUrl: string | null
  error: string | null
  csrfToken: string
}

type EmailProps = { email: string; onEmailChange: (email: string) => void }

export function PasswordLoginPage({
  instanceName,
  next,
  googleUrl,
  error,
  csrfToken,
}: PasswordLoginPageProps) {
  const [email, setEmail] = useState('')
  return (
    <AuthLayout>
      <div className="tw:flex tw:min-h-0 tw:w-full tw:flex-1 tw:flex-col tw:gap-6">
        <LoginCard>
          {googleUrl ? (
            <LoginHeading
              title="External User Access"
              description="For partners, investors, and other external users."
            />
          ) : (
            <LoginHeading
              title="Sign In"
              description={`Sign in to ${instanceName || 'your workspace'}.`}
            />
          )}
          {error ? (
            <Alert variant="error" role="alert" className="tw:text-left">
              {error}
            </Alert>
          ) : null}
          <UrlTabs
            label="Sign in or sign up"
            source={{ param: 'tab' }}
            defaultTab="signin"
            resetParams={['error']}
            tabs={[
              {
                id: 'signin',
                title: 'Sign In',
                content: (
                  <SignInForm
                    next={next}
                    csrfToken={csrfToken}
                    email={email}
                    onEmailChange={setEmail}
                  />
                ),
              },
              {
                id: 'signup',
                title: 'First Time? Sign Up',
                content: <SignUpForm email={email} onEmailChange={setEmail} />,
              },
            ]}
          />
          {googleUrl ? (
            <>
              <Divider />
              <Button asChild block variant="secondary">
                <AppLink href={googleUrl}>
                  <GoogleIcon />
                  Internal user? Sign in with Google
                </AppLink>
              </Button>
            </>
          ) : null}
        </LoginCard>
      </div>
    </AuthLayout>
  )
}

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
    <div className="tw:flex tw:flex-col tw:gap-4">
      <form.AppForm>
        <form.FormBody {...formProps}>
          <form.AppField
            name="email"
            validators={{ onSubmit: requiredText('Enter your email address') }}
            listeners={{ onChange: ({ value }) => onEmailChange(value) }}
          >
            {(field) => (
              <field.TextField
                label="Email Address"
                type="email"
                placeholder="your@email.com"
                autoComplete="username"
                autoFocus
              />
            )}
          </form.AppField>
          <form.AppField name="password">
            {(field) => (
              <field.TextField
                label="Password"
                type="password"
                placeholder="Enter your password"
                autoComplete="current-password"
              />
            )}
          </form.AppField>
          <Button type="submit" variant="primary" block>
            Sign In
          </Button>
        </form.FormBody>
      </form.AppForm>
      <Link href="/auth/password/reset" target="_self" className="tw:self-center">
        Forgot Password?
      </Link>
    </div>
  )
}

function SignUpForm({ email, onEmailChange }: EmailProps) {
  const { form, formProps } = useNativeForm({
    action: '/auth/password/setup/request',
    label: 'Request access',
    defaultValues: { email },
  })
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <p className="tw:text-sm tw:text-muted-foreground">
        Enter your email to receive a setup link. You must be pre-approved by an administrator.
      </p>
      <form.AppForm>
        <form.FormBody {...formProps}>
          <form.AppField
            name="email"
            validators={{ onSubmit: requiredText('Enter your email address') }}
            listeners={{ onChange: ({ value }) => onEmailChange(value) }}
          >
            {(field) => (
              <field.TextField
                label="Email Address"
                type="email"
                placeholder="your@email.com"
                autoComplete="username"
              />
            )}
          </form.AppField>
          <Button type="submit" variant="primary" block>
            Request Access
          </Button>
        </form.FormBody>
      </form.AppForm>
      <p className="tw:text-sm tw:text-muted-foreground">
        We'll send you an email with instructions to set up your password.
      </p>
    </div>
  )
}
