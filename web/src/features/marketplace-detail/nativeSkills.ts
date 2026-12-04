export const NATIVE_SKILLS_QUERY = ['native-skill-status'] as const

export interface NativeSkillIdentity {
  marketplace: string
  plugin: string
  name?: string
}

export function nativeSkillIdentity(path: string): NativeSkillIdentity | null {
  const segments = path.split(/[?#]/, 1)[0]?.split('/')
  if (segments?.[1] !== 'marketplace') return null
  try {
    if (segments[2] === 'curated' && segments[5] === 'skill' && segments.length === 7) {
      return {
        marketplace: decodeURIComponent(segments[3]!),
        plugin: decodeURIComponent(segments[4]!),
        name: decodeURIComponent(segments[6]!),
      }
    }
    if (segments[2] === 'flea' && segments[3]) {
      const plugin = decodeURIComponent(segments[3])
      if (segments.length === 4) return { marketplace: 'store', plugin }
      if (segments[4] === 'skill' && segments.length === 6)
        return { marketplace: 'store', plugin, name: decodeURIComponent(segments[5]!) }
    }
  } catch {
    return null
  }
  return null
}
