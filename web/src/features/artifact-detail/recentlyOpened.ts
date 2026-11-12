import { useEffect } from 'react'
import { readBootstrap } from '../../bootstrap'

const RECORDED_LIMIT = 100
const recorded = new Set<string>()

export const recentlyOpenedOn = (): boolean => {
  if (typeof document === 'undefined') return false
  try {
    return readBootstrap().switches?.artifact_recently_opened === true
  } catch {
    return false
  }
}

function remember(key: string): void {
  recorded.add(key)
  if (recorded.size > RECORDED_LIMIT) {
    const oldest = recorded.values().next().value
    if (oldest !== undefined) recorded.delete(oldest)
  }
}

export function useRecordOpen(
  artifactId: string,
  navigationKey: string,
  loaded: boolean,
  record: (id: string) => Promise<void>,
  isOn: () => boolean = recentlyOpenedOn,
): void {
  useEffect(() => {
    const key = `${navigationKey}\n${artifactId}`
    if (!loaded || recorded.has(key) || !isOn()) return
    remember(key)
    record(artifactId).catch(() => undefined)
  }, [artifactId, navigationKey, loaded, record, isOn])
}
