import { Button } from '@keboola/design'
import { useFormValues } from './useFormValues'

function announceIdentityChange() {
  try {
    new BroadcastChannel('agnes-identity').postMessage({ type: 'changed' })
  } catch {
    return
  }
}

export interface LogoutPageProps {
  brand: string
  email: string
  csrfToken: string
}

export function LogoutPage({ brand, email, csrfToken }: LogoutPageProps) {
  const formRef = useFormValues({ csrf_token: csrfToken })
  return (
    <div className="container confirm-screen">
      <h1>Log out?</h1>
      <p>
        Sign out of {brand || 'Agnes'} on this browser as <strong>{email}</strong>.
      </p>
      <form ref={formRef} method="POST" action="/auth/logout" onSubmit={announceIdentityChange}>
        <Button type="submit" variant="primary">
          Log out
        </Button>
      </form>
    </div>
  )
}
