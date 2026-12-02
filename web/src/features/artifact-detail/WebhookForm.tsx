import { Button, Checkbox, FormGroup, Label, TextInput } from '@keboola/design'
import { useId, useState } from 'react'
import { Note } from '../../patterns'
import { testResultLine, type Line } from '../artifact-watches/text'
import { AUTH_HEADER_HELP, authHeaderFrom } from '../artifacts-filters/watchChannelApi'
import type { DeliveryTestResult, WebhookCreate } from './api'
import { STATUS_EVENTS } from './settings'
import { WEBHOOK_EVENTS, emptyWebhookForm, webhookBody, type WebhookForm as Form } from './webhooks'

export interface WebhookFormProps {
  busy: boolean
  error: string | null
  finalEventsEnabled?: boolean
  statusEventsEnabled?: boolean
  onTestUrl: (
    url: string,
    header: { name: string; value: string } | null,
  ) => Promise<DeliveryTestResult>
  onAdd: (body: WebhookCreate, reset: () => void) => void
}

export function WebhookForm({
  busy,
  error,
  finalEventsEnabled = false,
  statusEventsEnabled = true,
  onTestUrl,
  onAdd,
}: WebhookFormProps) {
  const ids = { url: useId(), name: useId(), value: useId(), events: useId() }
  const [form, setForm] = useState<Form>(emptyWebhookForm)
  const [problem, setProblem] = useState<string | null>(null)
  const [result, setResult] = useState<Line | null>(null)
  const set = (patch: Partial<Form>) => setForm((current) => ({ ...current, ...patch }))

  const test = async () => {
    setResult(null)
    if (!form.url.trim()) {
      setResult({ text: "Enter the receiver's URL first.", failed: true })
      return
    }
    try {
      const header = authHeaderFrom(form.headerName, form.headerValue)
      setResult({ text: 'Sending a test delivery…', failed: false })
      setResult(testResultLine(await onTestUrl(form.url.trim(), header)))
    } catch (failure) {
      setResult({
        text: failure instanceof Error ? failure.message : String(failure),
        failed: true,
      })
    }
  }

  const add = () => {
    setProblem(null)
    try {
      onAdd(webhookBody(form, finalEventsEnabled), () => {
        setForm(emptyWebhookForm())
        setResult(null)
      })
    } catch (failure) {
      setProblem(failure instanceof Error ? failure.message : String(failure))
    }
  }

  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      <p className="tw:m-0 tw:text-sm tw:font-semibold">Add a webhook</p>
      <FormGroup>
        <Label htmlFor={ids.url}>Receiver URL</Label>
        <div className="tw:grid tw:gap-2 tw:grid-cols-[1fr_auto]">
          <TextInput
            id={ids.url}
            type="url"
            value={form.url}
            placeholder="https://example.com/hooks/agnes"
            onValueChange={(url) => set({ url })}
          />
          <Button variant="secondary" size="small" onClick={() => void test()}>
            Send test
          </Button>
        </div>
      </FormGroup>
      <div className="tw:grid tw:gap-2 tw:sm:grid-cols-2">
        <FormGroup>
          <Label htmlFor={ids.name}>Auth header name (optional)</Label>
          <TextInput
            id={ids.name}
            value={form.headerName}
            placeholder="Authorization"
            autoComplete="off"
            onValueChange={(headerName) => set({ headerName })}
          />
        </FormGroup>
        <FormGroup>
          <Label htmlFor={ids.value}>Auth header value</Label>
          <TextInput
            id={ids.value}
            type="password"
            value={form.headerValue}
            autoComplete="new-password"
            onValueChange={(headerValue) => set({ headerValue })}
          />
        </FormGroup>
      </div>
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{AUTH_HEADER_HELP}</p>
      {result && (
        <span
          role="status"
          className={result.failed ? 'tw:text-destructive' : 'tw:text-muted-foreground'}
        >
          {result.text}
        </span>
      )}
      <div className="tw:flex tw:flex-col tw:gap-2" role="group" aria-labelledby={ids.events}>
        <p id={ids.events} className="tw:m-0 tw:text-sm tw:font-medium">
          When
        </p>
        {WEBHOOK_EVENTS.filter(
          (e) =>
            (e.value !== 'final' || finalEventsEnabled) &&
            (statusEventsEnabled || !STATUS_EVENTS.has(e.value)),
        ).map((e) => (
          <Checkbox
            key={e.value}
            description={e.description}
            checked={form.events[e.value]}
            onCheckedChange={(checked: boolean) =>
              set({ events: { ...form.events, [e.value]: checked } })
            }
          >
            {e.title}
          </Checkbox>
        ))}
      </div>
      {(problem || error) && (
        <Note tone="danger" role="alert">
          {problem || error}
        </Note>
      )}
      <div>
        <Button size="small" disabled={busy} onClick={add}>
          {busy ? 'Adding…' : 'Add webhook'}
        </Button>
      </div>
    </div>
  )
}
