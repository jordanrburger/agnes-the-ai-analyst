import { Button } from '@keboola/design'
import { SignInBackLink } from '../../patterns/SignInPage'
import { useFormValues } from './useFormValues'
import { forgetSessionHints } from '../agents-list/sessionHints'
import { forgetPending } from '../chat/pendingSubmits'

function announceIdentityChange() {
  forgetSessionHints()
  forgetPending()
  try {
    new BroadcastChannel('agnes-identity').postMessage({ type: 'changed' })
  } catch {
    return
  }
}

export function LogoutForm({ csrfToken }: { csrfToken: string }) {
  const formRef = useFormValues({ csrf_token: csrfToken })
  return (
    <form
      ref={formRef}
      method="POST"
      action="/auth/logout"
      onSubmit={announceIdentityChange}
      className="tw:flex tw:flex-col tw:gap-3"
    >
      <Button type="submit" variant="primary" size="large" block>
        Log out
      </Button>
      <SignInBackLink href="/">Stay signed in</SignInBackLink>
    </form>
  )
}
