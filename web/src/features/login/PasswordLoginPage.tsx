import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useState } from 'react'
import { UrlTabs } from '../../patterns'
import { GoogleIcon } from './GoogleIcon'
import { Divider } from './LoginSplit'
import { useFormValues } from './useFormValues'

export interface PasswordLoginPageProps {
  instanceName: string
  next: string
  googleUrl: string | null
}

export function PasswordLoginPage({ instanceName, next, googleUrl }: PasswordLoginPageProps) {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const signInRef = useFormValues({ next })
  return (
    <div className="login-container">
      <div className="login-card">
        {googleUrl ? (
          <>
            <h2>External User Access</h2>
            <p className="login-description">For partners, investors, and other external users.</p>
          </>
        ) : (
          <>
            <h2>Sign In</h2>
            <p className="login-description">Sign in to {instanceName || 'your workspace'}.</p>
          </>
        )}
        <UrlTabs
          label="Sign in or sign up"
          source={{ param: 'tab' }}
          defaultTab="signin"
          tabs={[
            {
              id: 'signin',
              title: 'Sign In',
              content: (
                <>
                  <form
                    ref={signInRef}
                    method="POST"
                    action="/auth/password/login/web"
                    className="login-form"
                  >
                    <FormGroup>
                      <Label htmlFor="email-signin">Email Address</Label>
                      <TextInput
                        id="email-signin"
                        name="email"
                        type="email"
                        value={email}
                        onValueChange={setEmail}
                        placeholder="your@email.com"
                        required
                        autoComplete="username"
                        autoFocus
                      />
                    </FormGroup>
                    <FormGroup>
                      <Label htmlFor="password">Password</Label>
                      <TextInput
                        id="password"
                        name="password"
                        type="password"
                        value={password}
                        onValueChange={setPassword}
                        placeholder="Enter your password"
                        autoComplete="current-password"
                      />
                    </FormGroup>
                    <Button type="submit" variant="primary" className="btn-block">
                      Sign In
                    </Button>
                  </form>
                  <div className="login-links">
                    <Button asChild variant="invisible" className="btn-link">
                      <a href="/auth/password/reset">Forgot Password?</a>
                    </Button>
                  </div>
                </>
              ),
            },
            {
              id: 'signup',
              title: 'First Time? Sign Up',
              content: (
                <>
                  <p className="tab-description">
                    Enter your email to receive a setup link. You must be pre-approved by an
                    administrator.
                  </p>
                  <form method="POST" action="/auth/password/setup/request" className="login-form">
                    <FormGroup>
                      <Label htmlFor="email-signup">Email Address</Label>
                      <TextInput
                        id="email-signup"
                        name="email"
                        type="email"
                        value={email}
                        onValueChange={setEmail}
                        placeholder="your@email.com"
                        required
                        autoComplete="username"
                      />
                    </FormGroup>
                    <Button type="submit" variant="primary" className="btn-block">
                      Request Access
                    </Button>
                  </form>
                  <p className="signup-note">
                    We'll send you an email with instructions to set up your password.
                  </p>
                </>
              ),
            },
          ]}
        />
        {googleUrl ? (
          <>
            <Divider />
            <Button asChild variant="secondary" className="btn-block">
              <a href={googleUrl}>
                <GoogleIcon />
                Internal user? Sign in with Google
              </a>
            </Button>
          </>
        ) : null}
      </div>
    </div>
  )
}
