import type { components } from '../../api/schema'
import { pluralWord, pluralize } from '../../patterns/pluralize'
import { call } from '../people/api'
import { ADMIN_DIRECTORY_KEY } from './api'

export type MainSourceOut = components['schemas']['MainSourceOut']
export type MainSourcePlanOut = components['schemas']['MainSourcePlanOut']
export type MainSourceSetOut = components['schemas']['MainSourceSetOut']
export type MainSourceGroup = components['schemas']['MainSourceGroup']
export type MainSourcePerson = components['schemas']['MainSourcePerson']

export const mainSourceKey = [...ADMIN_DIRECTORY_KEY, 'main-source'] as const

const PATH = '/api/admin/directory/main-source'

export const readMainSource = (): Promise<MainSourceOut> => call('GET', PATH)

export const previewMainSource = (source: string | null): Promise<MainSourcePlanOut> =>
  call('POST', `${PATH}/preview`, { source })

export const setMainSource = (source: string | null, planId: string): Promise<MainSourceSetOut> =>
  call('PUT', PATH, { source, plan_id: planId })

export interface MainSourceLine {
  key: 'leaving' | 'edited_leaving' | 'returning' | 'departures' | 'primary_emails'
  sentence: string
  group: MainSourceGroup
}

const people = (n: number) => pluralize(n, 'person', 'people')

export function mainSourceLines(plan: MainSourcePlanOut): MainSourceLine[] {
  const lines: MainSourceLine[] = []
  const add = (key: MainSourceLine['key'], sentence: (count: number) => string) => {
    const group = plan[key]
    if (group.count > 0) lines.push({ key, sentence: sentence(group.count), group })
  }
  add(
    'leaving',
    (n) =>
      `${people(n)} held only by Okta, Google or Microsoft ${pluralWord(n, 'leaves', 'leave')} the directory.`,
  )
  add(
    'edited_leaving',
    (n) =>
      `${people(n)} with an admin edit ${pluralWord(n, 'leaves', 'leave')} too; add them to the directory from Review if they belong.`,
  )
  add('returning', (n) => `${people(n)} ${pluralWord(n, 'comes', 'come')} back to the directory.`)
  add(
    'departures',
    (n) => `${pluralize(n, 'person’s departure changes', 'people’s departures change')}.`,
  )
  add(
    'primary_emails',
    (n) =>
      `${people(n)} ${pluralWord(n, 'gets', 'get')} a new primary email the next time the main source sends them.`,
  )
  return lines
}

export const mainSourceSummary = (plan: MainSourcePlanOut): string[] =>
  mainSourceLines(plan).map((line) => line.sentence)
