import { Button, ClipboardButton } from '@keboola/design'
import { useMutation } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { apiErrorCode, humanError } from '../../api/errorMessages'
import { CodeBlock, CopyValue, Note, Timestamp } from '../../patterns'
import { dataAppDetailApi } from './api'
import type { DataAppDetail } from './types'

const PLACEHOLDER = 'PUSH_ADDRESS'

function credentialExpiry(address: string): Date | null {
  try {
    const payload = new URL(address).password.split('.')[1]
    if (!payload) return null
    const base64 = payload.replace(/-/g, '+').replace(/_/g, '/')
    const claims = JSON.parse(atob(base64.padEnd(Math.ceil(base64.length / 4) * 4, '='))) as {
      exp?: unknown
    }
    return typeof claims.exp === 'number' ? new Date(claims.exp * 1000) : null
  } catch {
    return null
  }
}

function firstPush(address: string, folder: string): string {
  return [
    `git clone '${address}' ${folder}`,
    `cd ${folder}`,
    'git add .',
    'git commit -m "First version"',
    'git push origin HEAD:main',
  ].join('\n')
}

function pushError(error: unknown): string {
  if (apiErrorCode(error) === 'owner_cannot_author')
    return "The app's owner is no longer allowed to build apps, so a push address would not work. Ask an admin to give the owner Build apps access in Access."
  return humanError(error)
}

export function PushAccessSection({ api, app }: { api: ApiClient; app: DataAppDetail }) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const mint = useMutation({
    mutationFn: () => client.pushAddress(app.slug),
    meta: { errorShownInline: true },
  })
  const address = mint.data?.git_clone_url
  const expires = address ? credentialExpiry(address) : null
  return (
    <div id="dda-push-access" className="tw:flex tw:min-w-0 tw:flex-col tw:gap-4">
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        The app&apos;s code lives in a git repository this instance keeps for it. To push code, get
        a push address: a git address with a credential in it that works for 24 hours and only for
        this app&apos;s repository. Each new address is a new credential.
      </p>
      {address ? (
        <>
          <CopyValue label="Push address" value={address} secret />
          <p className="tw:m-0 tw:text-sm">
            {expires ? (
              <>
                Works until <Timestamp value={expires} mode="absolute" />.
              </>
            ) : (
              'Works for 24 hours.'
            )}{' '}
            Anyone who has it can push code to this app until then, so do not share it or put it in
            a file you commit.
          </p>
          <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-2">
            <p className="tw:m-0 tw:text-sm">
              First push: clone the repository into a new folder, put your code in it (with{' '}
              <code>agnes-config/jobs.json</code> if the app runs jobs), then commit and push. Copy
              commands puts the push address in for you.
            </p>
            <CodeBlock code={firstPush(PLACEHOLDER, app.slug)} label="Commands for a first push" />
            <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
              <ClipboardButton
                text={firstPush(address, app.slug)}
                tooltip="Copied"
                variant="secondary"
                size="small"
              >
                Copy commands
              </ClipboardButton>
              <Button
                type="button"
                variant="secondary"
                size="small"
                disabled={mint.isPending}
                onClick={() => mint.mutate()}
              >
                {mint.isPending ? 'Getting…' : 'Get a new address'}
              </Button>
            </div>
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
              Then choose Deploy at the top of this page. When the address expires, get a new one
              and run <code>git remote set-url origin</code> with it in that folder.
            </p>
          </div>
        </>
      ) : (
        <div>
          <Button
            type="button"
            variant="secondary"
            disabled={mint.isPending}
            onClick={() => mint.mutate()}
          >
            {mint.isPending ? 'Getting…' : 'Get push address'}
          </Button>
        </div>
      )}
      {mint.isError && (
        <Note tone="neutral" icon="danger" role="alert">
          {pushError(mint.error)}
        </Note>
      )}
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        In a terminal with the agnes command line you can run{' '}
        <code>agnes app git-credential {app.slug}</code> instead.
      </p>
    </div>
  )
}
