import templates from './reachWords.json'

export type ReachAccess = 'owner' | 'viewer'

export const possessive = (name: string) => `${name}’${name.endsWith('s') ? '' : 's'}`

const fill = (template: string, owner: string, service = '') =>
  template
    .split('{owners}')
    .join(possessive(owner))
    .split('{owner}')
    .join(owner)
    .split('{service}')
    .join(service)

export const VIEWER_REACH = templates.viewer

export function reachWords(access: ReachAccess, owner: string, openEnded: boolean): string {
  if (access === 'viewer') return VIEWER_REACH
  return fill(openEnded ? templates.open_ended : templates.limited, owner)
}

export function sharedReachWords(access: ReachAccess, owner: string, openEnded: boolean): string {
  if (access === 'viewer') return VIEWER_REACH
  return fill(openEnded ? templates.shared_open_ended : templates.shared_limited, owner)
}

export function reachLine(areas: string[], phrase: string): string {
  const words = areas.map((area, i) => (i === 0 ? area : area.toLowerCase()))
  const list =
    words.length < 2 ? (words[0] ?? '') : `${words.slice(0, -1).join(', ')} and ${words.at(-1)}`
  return `${list}: ${phrase}`
}

export function actsAsWords(service: string, owner: string): string {
  return fill(templates.acts_as, owner, service)
}

export function ownerNotConnectedWords(service: string, owner: string): string {
  return fill(templates.owner_not_connected, owner, service)
}
