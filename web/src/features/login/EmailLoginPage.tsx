import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { Fragment, useState } from 'react'
import { Divider, LoginSplit } from './LoginSplit'
import { NativeForm } from './NativeForm'

export interface EmailLoginPageProps {
  instanceName: string
  next: string
  allowedDomains: readonly string[]
}

export function EmailLoginPage({ instanceName, next, allowedDomains }: EmailLoginPageProps) {
  const [email, setEmail] = useState('')
  return (
    <LoginSplit
      features={
        <>
          <h1 className="features-title">{instanceName}</h1>
          <p className="features-subtitle">
            Enter your email address and we'll send you a sign-in link.
          </p>
        </>
      }
    >
      <h2>Sign In with Email</h2>
      <p className="login-description">
        We'll send a magic link to your email. Click it to sign in — no password needed.
      </p>
      <NativeForm
        action="/auth/email/send-link/web"
        label="Send sign-in link"
        values={{ next }}
        style={{ width: '100%', maxWidth: 320 }}
      >
        <FormGroup>
          <Label htmlFor="email">Email Address</Label>
          <TextInput
            id="email"
            name="email"
            type="email"
            value={email}
            onValueChange={setEmail}
            placeholder={`you@${allowedDomains[0] ?? 'company.com'}`}
            required
            autoComplete="username"
            autoFocus
          />
        </FormGroup>
        <Button type="submit" variant="primary" className="btn-block">
          Send Sign-In Link
        </Button>
      </NativeForm>
      {allowedDomains.length ? (
        <p className="login-note">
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
      <Button asChild variant="secondary" className="btn-block login-provider-btn">
        <a href="/login">Back to Login</a>
      </Button>
    </LoginSplit>
  )
}
