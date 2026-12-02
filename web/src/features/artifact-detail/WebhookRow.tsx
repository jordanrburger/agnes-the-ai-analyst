import { Button } from '@keboola/design'
import { useState } from 'react'
import { StatusMark } from '../../patterns'
import { eventList, testResultLine, type Line } from '../artifact-watches/text'
import type { DeliveryTestResult, Webhook } from './api'
import { failureText } from './webhooks'

export interface WebhookRowProps {
  webhook: Webhook
  onTest: () => Promise<DeliveryTestResult>
  onGuide?: () => void
  onRemove?: () => void
  statusEvents?: boolean
}

export function WebhookRow({
  webhook,
  onTest,
  onGuide,
  onRemove,
  statusEvents = true,
}: WebhookRowProps) {
  const [result, setResult] = useState<Line | null>(null)
  const [testing, setTesting] = useState(false)
  const failures = failureText(webhook)
  const test = async () => {
    setTesting(true)
    setResult(null)
    try {
      setResult(testResultLine(await onTest()))
    } catch (error) {
      setResult({
        text: `Test failed — ${error instanceof Error ? error.message : 'no answer'}`,
        failed: true,
      })
    } finally {
      setTesting(false)
    }
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-1 tw:py-2">
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        <span className="tw:font-semibold">URL</span>
        <span className="tw:break-all">{webhook.url}</span>
        {webhook.active === false && <StatusMark tone="paused" compact />}
      </div>
      <span className="tw:text-muted-foreground">
        {eventList(webhook.events, statusEvents)}
        {webhook.auth_header_name && ` · Auth header: ${webhook.auth_header_name}`}
      </span>
      {failures && <StatusMark tone="failed" label={failures} />}
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        <Button variant="secondary" size="small" disabled={testing} onClick={() => void test()}>
          {testing ? 'Sending a test…' : 'Send test'}
        </Button>
        {onGuide && (
          <Button variant="invisible" size="small" onClick={onGuide}>
            How to verify
          </Button>
        )}
        {onRemove && (
          <Button variant="danger" size="small" onClick={onRemove}>
            Remove
          </Button>
        )}
        {result && (
          <span
            role="status"
            className={result.failed ? 'tw:text-destructive' : 'tw:text-muted-foreground'}
          >
            {result.text}
          </span>
        )}
      </div>
    </div>
  )
}
