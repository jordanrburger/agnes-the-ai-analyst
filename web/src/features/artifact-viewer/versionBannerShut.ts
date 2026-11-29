import { useCallback, useState } from 'react'

const KEY = 'artifact-viewer:version-banner-shut'

export const versionBannerKey = (artifactId: string, version: number): string =>
  `${KEY}:${artifactId}:${version}`

const readShut = (key: string): boolean => {
  try {
    return window.localStorage.getItem(key) === '1'
  } catch {
    return false
  }
}

const writeShut = (key: string): void => {
  try {
    window.localStorage.setItem(key, '1')
  } catch {
    return
  }
}

export const useVersionBannerShut = (artifactId: string, version: number | null) => {
  const key = version === null ? null : versionBannerKey(artifactId, version)
  const [shutNow, setShutNow] = useState<ReadonlySet<string>>(() => new Set())
  const shut = key !== null && (shutNow.has(key) || readShut(key))
  const dismiss = useCallback(() => {
    if (key === null) return
    writeShut(key)
    setShutNow((keys) => new Set(keys).add(key))
  }, [key])
  return { shut, dismiss }
}
