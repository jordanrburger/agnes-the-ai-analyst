import type { ShareState } from './model'

export type Reach = 'groups' | 'everyone' | 'public'

export interface Person {
  id: string
  email: string
  name: string
  level: string
}

export interface PersonHit {
  user_id: string
  email: string
  name?: string | null
}

export function reachOf(state: Pick<ShareState, 'audience'>): Reach {
  if (state.audience === 'public_link') return 'public'
  if (state.audience === 'everyone') return 'everyone'
  return 'groups'
}

export function peopleOf(state: Pick<ShareState, 'users'>): Person[] {
  return (state.users ?? [])
    .filter((u) => !!u.email)
    .map((u) => ({
      id: u.user_id,
      email: u.email ?? '',
      name: u.name || u.email || u.user_id,
      level: u.level || 'read',
    }))
}

export function peopleChanged(before: Person[], after: Person[]): boolean {
  if (before.length !== after.length) return true
  const levels = new Map(before.map((p) => [p.id, p.level]))
  return after.some((p) => levels.get(p.id) !== p.level)
}

export function addPerson(people: Person[], hit: PersonHit): Person[] {
  if (people.some((p) => p.id === hit.user_id)) return people
  return [
    ...people,
    { id: hit.user_id, email: hit.email, name: hit.name || hit.email, level: 'read' },
  ]
}

export function reachChoices(instance: string | null | undefined, publicLinks: boolean) {
  const choices: { value: Reach; title: string; description: string }[] = [
    {
      value: 'groups',
      title: 'Only the people and groups above',
      description: 'Nobody else can open the link.',
    },
    {
      value: 'everyone',
      title: instance ? `Everyone signed in to ${instance}` : 'Everyone signed in',
      description: 'Anyone with an account can open the link.',
    },
  ]
  if (publicLinks)
    choices.push({
      value: 'public',
      title: 'Anyone with the link',
      description: 'No sign-in needed. Add a password from the page’s ⋯ menu.',
    })
  return choices
}

export interface ReachWrite {
  method: 'PATCH' | 'PUT'
  path: 'audience' | 'visibility'
  body: Record<string, string>
}

export function reachWrites(from: Reach, to: Reach): ReachWrite[] {
  if (from === to) return []
  const writes: ReachWrite[] = []
  if (to !== 'public')
    writes.push({
      method: 'PATCH',
      path: 'audience',
      body: { instance_audience: to === 'everyone' ? 'everyone' : 'shared' },
    })
  if (to === 'public' || from === 'public')
    writes.push({
      method: 'PUT',
      path: 'visibility',
      body: { visibility: to === 'public' ? 'public' : 'instance' },
    })
  return writes
}

export interface Reader {
  name?: string | null
  kind?: string | null
  last_read_at?: string | null
  opens?: number | null
}
