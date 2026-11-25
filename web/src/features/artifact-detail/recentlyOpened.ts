import { useEffect } from 'react'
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
  navigationKey: string,
  loaded: boolean,
  record: (id: string) => Promise<void>,
  isOn: () => boolean = recentlyOpenedOn,
): void {
  useEffect(() => {
    if (!loaded || !isOn()) return
    record(artifactId).catch(() => undefined)
  }, [artifactId, navigationKey, loaded, record, isOn])
}
