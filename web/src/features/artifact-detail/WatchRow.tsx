import { Button } from '@keboola/design'
import { useState } from 'react'
import { StatusMark } from '../../patterns'
import { deliveryLine, eventList, testResultLine, type Line } from '../artifact-watches/text'
import type { ArtifactWatch, DeliveryTestResult } from './api'

export interface WatchRowProps {
  watch: ArtifactWatch
  removeLabel: string
  onRemove: () => void
  onTest?: (channelId: string) => Promise<DeliveryTestResult>
  statusEvents?: boolean
}

const kindLabel = (watch: ArtifactWatch) => (watch.target_kind === 'url' ? 'My URL' : 'My agent')

export function WatchRow({
  watch,
  removeLabel,
  onRemove,
  onTest,
  statusEvents = true,
}: WatchRowProps) {
  const [result, setResult] = useState<Line | null>(null)
  const delivery = deliveryLine({
    last_status: watch.channel_last_status ?? watch.last_status,
    last_error: watch.channel_last_error ?? watch.last_error,
    last_delivery_at: watch.channel_last_delivery_at,
    last_event_at: watch.last_event_at,
  })
  const channelId = watch.channel_id
  const test = async (id: string, send: (id: string) => Promise<DeliveryTestResult>) => {
    setResult({ text: 'Sending a test…', failed: false })
    try {
      setResult(testResultLine(await send(id)))
    } catch (error) {
      setResult({ text: error instanceof Error ? error.message : String(error), failed: true })
    }
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-1 tw:py-2">
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        <span className="tw:font-semibold">{kindLabel(watch)}</span>
        <span>{watch.channel_name || 'Your default channel'}</span>
        {watch.channel_active === false && <StatusMark tone="paused" compact />}
      </div>
      <span className="tw:text-muted-foreground">{eventList(watch.events, statusEvents)}</span>
      <span className={delivery.failed ? 'tw:text-destructive' : 'tw:text-muted-foreground'}>
        {delivery.text}
      </span>
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        {onTest && channelId && (
          <Button variant="secondary" size="small" onClick={() => void test(channelId, onTest)}>
            Send test
          </Button>
        )}
        <Button variant="danger" size="small" onClick={onRemove}>
          {removeLabel}
        </Button>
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
