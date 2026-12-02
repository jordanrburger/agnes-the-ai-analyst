import { Button, Checkbox, FormGroup, Label, RadioGroup } from '@keboola/design'
import { useState } from 'react'
import { DialogShell } from '../../patterns'
import { toast } from '../../patterns/toast'
import { uploadsApi, type StoreKind } from './uploadsApi'
import type { ApiClient } from '../../api/client'
import { STORE_ACCEPT, STORE_MAX_BYTES, storeError, storeHome, storeSavedCopy } from './uploadCopy'
import { useStoreHomeLabel } from './useStoreHome'
import { UploadDropZone } from './UploadDropZone'
import { AppLink } from '../../patterns/AppLink'
import { TEXT_LINK } from '../../patterns/textLink'

const KINDS: readonly { kind: StoreKind; label: string; hint: string }[] = [
  { kind: 'skill', label: 'Skill', hint: 'Folder with SKILL.md' },
  { kind: 'agent', label: 'Agent', hint: '.md + frontmatter' },
  { kind: 'plugin', label: 'Plugin', hint: '.claude-plugin/' },
]

export const StoreUploadDialog = ({
  api,
  brand,
  onClose,
  onSaved,
}: {
  api: ApiClient
  brand: string
  onClose: () => void
  onSaved?: (kind: StoreKind) => void
}) => {
  const homeLabel = useStoreHomeLabel()
  const home = storeHome(homeLabel)
  const [kind, setKind] = useState<StoreKind>('skill')
  const [file, setFile] = useState<File | null>(null)
  const [stack, setStack] = useState(true)
  const [share, setShare] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const submit = async () => {
    if (!file) return
    setError('')
    setBusy(true)
    try {
      const saved = await uploadsApi(api).saveToStore({ file, kind, share }, stack)
      toast.success(storeSavedCopy(saved, homeLabel), { timeout: 6000 })
      onClose()
      if (onSaved) onSaved(kind)
      else
        setTimeout(
          () => window.open(`/library?new=${encodeURIComponent(saved.id)}`, '_blank', 'noopener'),
          600,
        )
    } catch (failure: unknown) {
      setError(storeError(brand, failure, share))
    } finally {
      setBusy(false)
    }
  }

  return (
    <DialogShell
      open
      title="Upload a Skill, Agent, or Plugin"
      onDismiss={onClose}
      error={error}
      body={
        <p>
          Drop a ZIP (or .skill file) and it lands in your {home.name}, private to you. It goes
          through the same automated validation as{' '}
          <AppLink href="/store/new" className={TEXT_LINK}>
            the full upload page
          </AppLink>
          .
        </p>
      }
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            disabled={busy}
            disabledReason={file ? undefined : 'Choose a file first.'}
            onClick={() => void submit()}
          >
            {busy
              ? share
                ? 'Submitting…'
                : 'Saving…'
              : share
                ? 'Submit to Store'
                : `Save to ${home.name}`}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label>Type</Label>
        <RadioGroup<StoreKind>
          variant="radio-block"
          orientation="vertical"
          aria-label="Type"
          value={kind}
          onValueChange={setKind}
        >
          {KINDS.map((option) => (
            <RadioGroup.Item key={option.kind} value={option.kind} description={option.hint}>
              {option.label}
            </RadioGroup.Item>
          ))}
        </RadioGroup>
      </FormGroup>
      <UploadDropZone
        id="chat-store-file"
        accept={STORE_ACCEPT}
        maxSize={STORE_MAX_BYTES}
        file={file}
        hint="ZIP or .skill · Max 50 MB"
        disabled={busy}
        onFile={(chosen) => {
          setError('')
          setFile(chosen)
        }}
        onRejected={setError}
      />
      <Checkbox checked disabled description="Always. Private to you until you share it below.">
        Save to {home.yours}
      </Checkbox>
      <Checkbox
        checked={stack}
        onCheckedChange={(on) => setStack(on === true)}
        description="Lets the default agent use it in your next session."
      >
        Add to my agents
      </Checkbox>
      <Checkbox
        checked={share}
        onCheckedChange={(on) => setShare(on === true)}
        description="Submits it to the Store. Visible instance-wide once the automated review passes."
      >
        Share with everyone in the organization
      </Checkbox>
      <p>
        Name, description, and other metadata are read from the bundle's frontmatter. You can edit
        them from the item's page in {home.yours} afterwards.
      </p>
    </DialogShell>
  )
}
