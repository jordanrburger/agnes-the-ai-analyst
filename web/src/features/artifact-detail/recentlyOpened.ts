import { useEffect, useRef } from 'react'
import { readBootstrap } from '../../bootstrap'

export const recentlyOpenedOn = (): boolean => {
  if (typeof document === 'undefined') return false
  try {
    return readBootstrap().switches?.artifact_recently_opened === true
  } catch {
    return false
  }
}

export function useRecordOpen(
  artifactId: string,
  loaded: boolean,
  record: (id: string) => Promise<void>,
): void {
  const recorded = useRef<string | null>(null)
  useEffect(() => {
    if (!loaded || recorded.current === artifactId || !recentlyOpenedOn()) return
    recorded.current = artifactId
    record(artifactId).catch(() => undefined)
  }, [artifactId, loaded, record])
}
