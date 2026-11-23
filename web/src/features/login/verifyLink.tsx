import { Button } from '@keboola/design'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import { AppLink } from '../../patterns/AppLink'
import { confirmMagicLink } from './emailLink'

export function useMagicLinkSignIn(
  api: ApiClient,
  link: { email: string; token: string; next: string },
) {
  const [unusable, setUnusable] = useState(!link.email || !link.token)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  async function signIn() {
    setBusy(true)
    setError(null)
    try {
      const { redirect } = await confirmMagicLink(api, link)
      window.location.assign(redirect)
    } catch (err) {
      setBusy(false)
      if (err instanceof ApiError && err.status === 401) setUnusable(true)
      else setError(humanError(err))
    }
  }
  return { unusable, busy, error, signIn }
}

export function SignInWithLinkButton({ busy, onClick }: { busy: boolean; onClick: () => void }) {
  return (
    <Button
      type="button"
      variant="primary"
      size="large"
      block
      isLoading={busy}
      disabled={busy}
      onClick={onClick}
    >
      Sign in
    </Button>
  )
}

export function RequestNewLinkButton({ href }: { href: string }) {
  return (
    <Button asChild block size="large" variant="primary">
      <AppLink href={href}>Request a new link</AppLink>
    </Button>
  )
}
