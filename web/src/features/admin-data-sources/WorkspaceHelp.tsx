import { Button, ButtonInline } from '@keboola/design'
import { useState } from 'react'
import { AppLink, DialogShell } from '../../patterns'

export function WorkspaceHelp() {
  const [open, setOpen] = useState(false)
  return (
    <>
      <ButtonInline onClick={() => setOpen(true)}>Where is Google Workspace?</ButtonInline>
      <DialogShell
        open={open}
        title="Where is Google Workspace?"
        onDismiss={() => setOpen(false)}
        actions={
          <Button type="button" variant="invisible" onClick={() => setOpen(false)}>
            Close
          </Button>
        }
      >
        <p>Google Workspace is not in this list — neither of its roles produces tables here.</p>
        <p>
          As the <strong>identity provider</strong> it produces people: sign-in uses the{' '}
          <code>GOOGLE_CLIENT_ID</code> / <code>GOOGLE_CLIENT_SECRET</code> environment variables
          and <code>auth.allowed_domain</code> in <code>instance.yaml</code>, and the groups it owns
          appear in <AppLink href="/admin/access">Access</AppLink>.
        </p>
        <p>
          As the <strong>Drive, Gmail &amp; Calendar connector</strong> it runs in each
          analyst&apos;s own Claude Code session against their own account, extracting nothing onto
          this instance — its OAuth client lives in{' '}
          <AppLink href="/admin/datasource-credentials">Instance secrets</AppLink>.
        </p>
      </DialogShell>
    </>
  )
}
