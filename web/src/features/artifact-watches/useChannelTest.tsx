import { useState } from 'react'
import type { ArtifactWatchesApi } from './api'
import { testResultLine, type Line } from './text'

export const SEND_TEST = 'Send test'

export function useChannelTest(api: ArtifactWatchesApi, channelId: string) {
  const [testing, setTesting] = useState(false)
  const [result, setResult] = useState<Line | null>(null)

  const sendTest = async () => {
    setTesting(true)
    setResult({ text: 'Sending a test…', failed: false })
    try {
      setResult(testResultLine(await api.testChannel(channelId)))
    } catch (e) {
      setResult({ text: e instanceof Error ? e.message : String(e), failed: true })
    } finally {
      setTesting(false)
    }
  }

  return { testing, result, sendTest }
}

export function LineText({ line }: { line: Line }) {
  return <span className={line.failed ? 'tw:text-destructive' : undefined}>{line.text}</span>
}
