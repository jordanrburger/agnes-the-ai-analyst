import { Button, Checkbox, FormGroup, Label, Select, TextInput } from '@keboola/design'
import { useId } from 'react'
import { CopyValue, Note, StateView } from '../../patterns'
import { BuilderSection } from '../../patterns/BuilderShell'
import type { SectionChrome } from './SectionLoadFailure'
import type { MoreWork } from './useMoreWork'
import {
  LANGUAGES,
  languageOf,
  usageLines,
  vcard,
  voiceSummary,
  type VoiceForm,
} from './voiceModel'

function downloadVcard(file: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: 'text/vcard' }))
  const link = document.createElement('a')
  link.href = url
  link.download = `${file}.vcf`
  document.body.append(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

function CheckField({
  label,
  checked,
  disabled,
  onChange,
}: {
  label: string
  checked: boolean
  disabled: boolean
  onChange: (checked: boolean) => void
}) {
  const id = useId()
  return (
    <span className="tw:flex tw:items-center tw:gap-2">
      <Checkbox
        id={id}
        checked={checked}
        disabled={disabled}
        onCheckedChange={(value) => onChange(value === true)}
      />
      <Label htmlFor={id}>{label}</Label>
    </span>
  )
}

export function VoiceSection({
  chrome,
  work,
  ready,
  agentName,
  slug,
}: {
  chrome: SectionChrome
  work: MoreWork
  ready: boolean
  agentName: string
  slug: string
}) {
  const voice = work.voice
  const ids = { name: useId(), language: useId(), number: useId() }
  if (voice.hidden) return null
  const settings = voice.settings
  const form = voice.form
  const set = <K extends keyof VoiceForm>(key: K, value: VoiceForm[K]) =>
    form && voice.setForm({ ...form, [key]: value })
  const notReady = !ready && (
    <Note tone="warn">
      Calls are switched on, but an admin still has to finish setting them up. Until then nobody
      sees the Call button.
    </Note>
  )
  return (
    <BuilderSection
      {...chrome}
      title="Voice calls"
      note="how people call it"
      summary={voiceSummary(voice.loading ? undefined : (settings ?? null))}
    >
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Let people call this agent from its card or by phone, and see how much it is called.
      </p>
      {notReady}
      {voice.loading ? (
        <StateView state="loading" message="Loading voice settings…" />
      ) : !settings || !form ? (
        voice.loadError && (
          <Note tone="danger" role="alert">
            {voice.loadError}
          </Note>
        )
      ) : (
        <>
          <CheckField
            label="People can call this agent"
            checked={form.enabled}
            disabled={voice.busy}
            onChange={(enabled) => set('enabled', enabled)}
          />
          <FormGroup>
            <Label htmlFor={ids.name}>Voice — optional</Label>
            <TextInput
              id={ids.name}
              value={form.voiceName}
              maxLength={64}
              placeholder="Instance default"
              autoComplete="off"
              disabled={voice.busy}
              onValueChange={(voiceName) => set('voiceName', voiceName)}
            />
          </FormGroup>
          <FormGroup>
            <Label id={ids.language}>Language</Label>
            <Select
              aria-labelledby={ids.language}
              items={[...LANGUAGES]}
              value={form.language}
              disabled={voice.busy}
              onValueChange={(value) => set('language', languageOf(value ?? 'auto'))}
            />
          </FormGroup>
          <FormGroup>
            <Label htmlFor={ids.number}>Phone number — optional</Label>
            <TextInput
              id={ids.number}
              value={form.number}
              inputMode="tel"
              maxLength={16}
              placeholder="+420…"
              autoComplete="off"
              disabled={voice.busy}
              onValueChange={(number) => set('number', number)}
            />
            <FormGroup.Help>
              The number callers dial to reach this agent. Only people who registered their own
              number in their profile get through.
            </FormGroup.Help>
          </FormGroup>
          <CheckField
            label="Ask phone callers for their personal PIN"
            checked={form.requirePin}
            disabled={voice.busy}
            onChange={(requirePin) => set('requirePin', requirePin)}
          />
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            Callers set their PIN on their profile page. Browser calls do not ask for it.
          </p>
          {settings.extension != null && (
            <>
              <p className="tw:m-0 tw:text-sm">
                Agent extension: <strong>{settings.extension}</strong>
              </p>
              {settings.dial_string ? (
                <>
                  <CopyValue
                    label="Dial string"
                    value={settings.dial_string}
                    copiedLabel="Copied."
                  />
                  <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
                    Callers dial the switchboard {settings.switchboard_number} and type{' '}
                    {settings.extension}. Saved in a contact, the dial string waits a few seconds
                    and types the extension by itself.
                  </p>
                  <span className="tw:flex tw:gap-2">
                    <Button
                      variant="secondary"
                      size="small"
                      onClick={() =>
                        downloadVcard(
                          slug || 'agent',
                          vcard(agentName || slug || 'Agent', settings),
                        )
                      }
                    >
                      Add to contacts
                    </Button>
                  </span>
                </>
              ) : (
                <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
                  Callers type this code after dialling the switchboard, once an admin sets one up.
                </p>
              )}
            </>
          )}
          {usageLines(settings).map((line) => (
            <p key={line} className="tw:m-0 tw:text-sm tw:text-muted-foreground">
              {line}
            </p>
          ))}
          {voice.dirty && (
            <span className="tw:flex tw:items-center tw:gap-3">
              <span className="tw:text-sm tw:text-muted-foreground">
                Not saved yet. Use Save at the top.
              </span>
              <Button variant="secondary" size="small" disabled={voice.busy} onClick={voice.revert}>
                Revert
              </Button>
            </span>
          )}
          {voice.error && (
            <Note tone="danger" role="alert">
              {voice.error}
            </Note>
          )}
        </>
      )}
    </BuilderSection>
  )
}
