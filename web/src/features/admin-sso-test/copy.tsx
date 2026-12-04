import type { ReactNode } from 'react'
import type { components } from '../../api/schema'
import { currentBrand } from '../../brand'

export type SsoTestResult = components['schemas']['SsoTestResult']

export function verdict(r: SsoTestResult): { tone: 'danger' | 'neutral'; text: ReactNode } {
  if (r.error) return { tone: 'danger', text: claimError(r) }
  if (r.binding_refusal) return { tone: 'danger', text: bindingRefusal(r.binding_refusal) }
  return {
    tone: 'neutral',
    text: (
      <>
        The end-to-end exchange with {r.preset_label} <code>{r.realm}</code> succeeded and every
        check passed — a real “{r.display_name}” sign-in by this account would be accepted.
      </>
    ),
  }
}

function claimError(r: SsoTestResult): ReactNode {
  switch (r.error) {
    case 'sso_no_email':
      return (
        <>
          The token carried no usable email — the account has neither an <code>email</code> claim
          {r.preset === 'entra' ? ' nor a mail-shaped UPN' : ''}.
        </>
      )
    case 'sso_email_unverified':
      return (
        <>
          The identity provider did not confirm the account’s email as <strong>verified</strong> (
          <code>email_verified</code> is false, or the ID token omits it and no matching userinfo
          response confirms it) — this sign-in would be refused.
        </>
      )
    case 'sso_no_subject':
      return (
        <>
          The token carried no <code>{r.subject_claim}</code> claim — the stable user identifier
          this integration exists to capture.
        </>
      )
    case 'sso_wrong_tenant':
      return (
        <>
          The token’s <code>tid</code> does not match the configured tenant.
        </>
      )
    case 'sso_wrong_issuer':
      return (
        <>
          The token’s <code>iss</code> does not match the configured issuer URL.
        </>
      )
    case 'sso_wrong_audience':
      return (
        <>
          The token’s <code>aud</code> does not name this instance’s client ID.
        </>
      )
    case 'domain_not_allowed':
      return (
        <>
          The resolved email’s domain is <strong>not permitted</strong> by the configured allowlist
          — this sign-in would be refused.
        </>
      )
    default:
      return (
        <>
          The sign-in would be refused: <code>{r.error}</code>.
        </>
      )
  }
}

function bindingRefusal(refusal: string): ReactNode {
  if (refusal === 'deactivated')
    return (
      <>
        The claims are valid, but the {currentBrand().full} account this login resolves to is{' '}
        <strong>deactivated</strong> — a real sign-in would be refused.
      </>
    )
  if (refusal === 'sso_identity_conflict')
    return (
      <>
        The claims are valid, but this mailbox’s {currentBrand().full} account is already bound to a{' '}
        <strong>different</strong> external identity at the same provider — a real sign-in would be
        refused (<code>sso_identity_conflict</code>); unlink the stale identity or deactivate the
        account.
      </>
    )
  return (
    <>
      A real sign-in would be refused: <code>{refusal}</code>.
    </>
  )
}

export function realSignIn(r: SsoTestResult): ReactNode {
  const account = r.binding_account_email
  switch (r.binding_outcome) {
    case 'sign_in':
      if (r.binding_rename_refusal)
        return (
          <>
            sign in as {account}, which keeps its email instead of taking {r.email} (
            <code>{r.binding_rename_refusal}</code>)
          </>
        )
      return `sign in as ${account} (already linked to this external identity)`
    case 'rename':
      return `sign in as ${account} and change the account's email to ${r.email} right after`
    case 'attach':
      return `link existing account ${account} (first SSO sign-in attaches by email)`
    case 'replace':
      return `sign in as ${account}, replacing its stale binding from a previously configured identity provider`
    case 'create':
      return `create a NEW account for ${r.email}`
    case 'refused':
      return (
        <>
          be <strong>refused</strong>
          {account ? ` for ${account}` : ''} (<code>{r.binding_refusal}</code>)
        </>
      )
    default:
      return '—'
  }
}

export function domainVerdict(r: SsoTestResult): string {
  if (r.domain_allowed) return `${r.domain} is permitted`
  if (r.domain)
    return `${r.domain} is not permitted (allowed: ${(r.allowed_domains ?? []).join(', ')})`
  return '—'
}
