import { Button } from '@keboola/design'
import { Fragment } from 'react'
import { Divider, FeaturesSubtitle, FeaturesTitle, LoginHeading, LoginSplit } from './LoginSplit'
import { requiredText, useNativeForm } from './useNativeForm'

export interface EmailLoginPageProps {
  instanceName: string
  next: string
  allowedDomains: readonly string[]
}

export function EmailLoginPage({ instanceName, next, allowedDomains }: EmailLoginPageProps) {
  const { form, formProps } = useNativeForm({
    action: '/auth/email/send-link/web',
    label: 'Send sign-in link',
    defaultValues: { email: '' },
    values: { next },
  })
  return (
    <LoginSplit
      features={
        <>
          <FeaturesTitle>{instanceName}</FeaturesTitle>
          <FeaturesSubtitle>
            Enter your email address and we'll send you a sign-in link.
          </FeaturesSubtitle>
        </>
      }
    >
      <LoginHeading
        title="Sign In with Email"
        description="We'll send a magic link to your email. Click it to sign in — no password needed."
      />
      <form.AppForm>
        <form.FormBody {...formProps}>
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
        <a href="/login">Back to Login</a>
      </Button>
    </LoginSplit>
  )
}
