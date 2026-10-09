import { Button, Checkbox, FileUpload, Textarea, copyToClipboard } from '@keboola/design'
import { useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import {
  SettingsConfirmationRequired,
  shownValue,
  type SettingItem,
  type SettingValue,
} from '../../patterns/settingsParts'
import {
  exportable,
  exportText,
  ImportError,
  parseImport,
  planImport,
  type ImportPlan,
} from './transfer'

function download(filename: string, content: string) {
  const url = URL.createObjectURL(new Blob([content], { type: 'text/yaml' }))
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

function List({ label, values }: { label: string; values: string[] }) {
  if (!values.length) return null
  return (
    <li>
      {label}: {values.join(', ')}
    </li>
  )
}

/** The way back to the old page, kept for one release as a fallback. */
export function ClassicPageLink() {
  return (
    <Button variant="inline" size="small" asChild>
      <a href="/admin/server-config/classic">Open the classic page</a>
    </Button>
  )
}

/** Export (backup) and Import buttons, on the Server & operations page. */
export function TransferActions({
  items,
  instanceName,
  onImport,
}: {
  items: SettingItem[]
  instanceName: string
  /** Saves the imported values with any confirmations given; resolves with a plain confirmation. */
  onImport: (values: Record<string, SettingValue>, confirmations: string[]) => Promise<string>
}) {
  const [exporting, setExporting] = useState(false)
  const [importing, setImporting] = useState(false)
  const [source, setSource] = useState('')
  const [files, setFiles] = useState<File[]>([])
  const [plan, setPlan] = useState<ImportPlan | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)
  const [saving, setSaving] = useState(false)
  const [done, setDone] = useState<string | null>(null)
  const [asked, setAsked] = useState<SettingsConfirmationRequired | null>(null)
  const [confirmations, setConfirmations] = useState<string[]>([])

  const today = new Date().toISOString().slice(0, 10)
  const text = exportText(items, instanceName, today)
  const count = exportable(items).length
  const known = new Set(items.map((i) => i.key))

  const check = (content: string) => {
    setError(null)
    try {
      setAck(false)
      setPlan(planImport(parseImport(content, known), items))
    } catch (err) {
      setPlan(null)
      setError(err instanceof ImportError ? err.message : "Can't read this file.")
    }
  }
  const closeImport = () => {
    setImporting(false)
    setSource('')
    setFiles([])
    setPlan(null)
    setError(null)
    setDone(null)
    setAck(false)
    setAsked(null)
    setConfirmations([])
  }
  const [ack, setAck] = useState(false)
  const planned = plan
    ? Object.entries(plan.apply).flatMap(([key, after]) => {
        const item = items.find((i) => i.key === key)
        return item ? [{ item, after }] : []
      })
    : []
  const risky = planned.filter((p) => p.item.needsConfirmation)
  const toApply = plan ? Object.keys(plan.apply).length : 0
  const skipped = plan
    ? plan.unknown.length + plan.wrongKind.length + plan.locked.length + plan.notImportable.length
    : 0

  return (
    <>
      <Button variant="outline" size="small" onClick={() => setExporting(true)}>
        Export
      </Button>
      <Button variant="outline" size="small" onClick={() => setImporting(true)}>
        Import
      </Button>

      <DialogShell
        open={exporting}
        title="Export settings"
        onDismiss={() => setExporting(false)}
        actions={
          <>
            <Button variant="outline" onClick={() => setExporting(false)}>
              Close
            </Button>
            <Button
              variant="outline"
              onClick={() => {
                void copyToClipboard(text)
                setCopied(true)
              }}
            >
              {copied ? 'Copied' : 'Copy'}
            </Button>
            <Button onClick={() => download(`server-config-${today}.yaml`, text)}>Download</Button>
          </>
        }
      >
        <div className="tw:flex tw:flex-col tw:gap-3">
          <p className="tw:m-0">
            {count} setting{count === 1 ? ' differs' : 's differ'} from the defaults. Download them
            as a backup, or to set up another instance the same way with Import. Secrets and
            settings fixed by the server aren't included.
          </p>
          <pre
            className="tw:m-0 tw:p-3 tw:rounded-md tw:border tw:border-border tw:text-xs tw:overflow-auto"
            style={{ maxHeight: '50vh' }}
          >
            {text}
          </pre>
        </div>
      </DialogShell>

      <DialogShell
        open={importing}
        title="Import settings"
        onDismiss={closeImport}
        actions={
          <>
            <Button variant="outline" onClick={closeImport}>
              Cancel
            </Button>
            {done ? null : plan && toApply > 0 ? (
              <Button
                disabled={saving || (risky.length > 0 && !ack)}
                onClick={() => {
                  const given = asked ? [...confirmations, asked.confirmation] : confirmations
                  setSaving(true)
                  setError(null)
                  setAsked(null)
                  setConfirmations(given)
                  onImport(plan.apply, given).then(
                    (message) => {
                      setSaving(false)
                      setDone(message)
                    },
                    (err: unknown) => {
                      setSaving(false)
                      if (err instanceof SettingsConfirmationRequired) setAsked(err)
                      else setError(err instanceof Error ? err.message : String(err))
                    },
                  )
                }}
              >
                {saving
                  ? 'Saving…'
                  : asked
                    ? 'Confirm and save'
                    : `Save ${toApply} change${toApply === 1 ? '' : 's'}`}
              </Button>
            ) : (
              <Button onClick={() => check(source)} disabled={!source.trim()}>
                Check file
              </Button>
            )}
          </>
        }
      >
        <div className="tw:flex tw:flex-col tw:gap-3">
          <p className="tw:m-0">
            Bring in settings from an Export file, for example from a staging instance or a backup.
            You see every change before anything is saved.
          </p>
          <FileUpload
            maxFiles={1}
            onFilesChange={(picked: File[]) => {
              setFiles(picked)
              const file = picked[0]
              if (file)
                void file.text().then((content) => {
                  setSource(content)
                  check(content)
                })
            }}
          >
            <FileUpload.DropZone>
              <span className="tw:text-sm">Drop an exported file here, or click to choose one</span>
            </FileUpload.DropZone>
            <FileUpload.FileList files={files} onRemove={() => setFiles([])} />
          </FileUpload>
          <Textarea
            aria-label="Or paste the file contents"
            placeholder="Or paste the file contents"
            minRows={5}
            value={source}
            onValueChange={(next: string) => {
              setSource(next)
              setPlan(null)
              setError(null)
            }}
          />
          {asked && (
            <div className="tw:flex tw:flex-col tw:gap-1" role="alert">
              <strong>{asked.title}</strong>
              <p className="tw:m-0">{asked.body}</p>
            </div>
          )}
          {error && (
            <p className="tw:m-0 tw:text-destructive" role="alert">
              {plan ? error : `Can't read this file. ${error}`}
            </p>
          )}
          {done && (
            <p className="tw:m-0" role="status">
              {done}
            </p>
          )}
          {plan && (
            <div
              className="tw:p-3 tw:rounded-md tw:border tw:border-border tw:text-sm"
              role="status"
            >
              <p className="tw:m-0">
                <strong>
                  {toApply} change{toApply === 1 ? '' : 's'}
                </strong>{' '}
                to save.
                {plan.same.length > 0 && ` Already the same here: ${plan.same.join(', ')}.`}
              </p>
              <ul className="tw:m-0 tw:mt-2">
                {planned.map(({ item, after }) => (
                  <li key={item.key}>
                    <strong>{item.label}</strong>: {shownValue(item, item.value)} →{' '}
                    {shownValue(item, after)}
                    {item.needsConfirmation && ' (needs your confirmation)'}
                  </li>
                ))}
              </ul>
              {risky.length > 0 && (
                <div className="tw:mt-2">
                  <Checkbox checked={ack} onCheckedChange={(v: boolean) => setAck(v === true)}>
                    I've checked the changes marked as needing confirmation. Some change who can
                    sign in or put code and markup on every page.
                  </Checkbox>
                </div>
              )}
              {skipped > 0 && (
                <>
                  <p className="tw:m-0 tw:mt-2 tw:text-muted-foreground">Skipped:</p>
                  <ul className="tw:m-0 tw:text-muted-foreground">
                    <List label="Not managed on this page" values={plan.unknown} />
                    <List label="Wrong kind of value" values={plan.wrongKind} />
                    <List label="Set by the server here, ask your operator" values={plan.locked} />
                    <List label="Can't be imported" values={plan.notImportable} />
                  </ul>
                </>
              )}
            </div>
          )}
        </div>
      </DialogShell>
    </>
  )
}
