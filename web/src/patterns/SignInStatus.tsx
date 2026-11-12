import { Badge } from '@keboola/design'
import { signInStatus, type SignInState } from './statusWords'

export function SignInStatus({ state, quiet = false }: { state: SignInState; quiet?: boolean }) {
  if (quiet && state === 'connected') return null
  const { label, color } = signInStatus(state)
  return (
    <Badge variant="pill" color={color}>
      {label}
    </Badge>
  )
}
