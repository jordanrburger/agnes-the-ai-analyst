import { describe, expect, it } from 'vitest'
import {
  addSubject,
  addedReply,
  confidentMatch,
  runAddCommand,
  type StackCandidate,
} from './addCommand'

const item = (id: string, name: string, inStack = false): StackCandidate => ({
  id,
  name,
  description: null,
  in_stack: inStack,
  resource_type: 'data_package',
})

describe('addSubject', () => {
  it('reads a short imperative and strips filler words', () => {
    expect(addSubject('add the sales package.')).toEqual({
      subject: 'the sales package',
      query: 'sales',
    })
  })

  it('leaves prose and long sentences to the model', () => {
    expect(addSubject('Add the sales package, then explain churn. Thanks')).toBeNull()
    expect(addSubject('install one two three four five six seven eight nine')).toBeNull()
    expect(addSubject('show me sales')).toBeNull()
  })
})

describe('confidentMatch', () => {
  const items = [item('a', 'Sales'), item('b', 'Marketing'), item('c', 'Sales extras', true)]

  it('takes an exact name that is not in the stack yet', () => {
    expect(confidentMatch('sales', items)?.id).toBe('a')
  })

  it('does not pick between equally good candidates', () => {
    const tied = [item('x', 'Sales Reporting'), item('y', 'Sales Sandbox')]
    expect(confidentMatch('sales', tied)).toBeNull()
  })

  it('does not guess on a weak match', () => {
    expect(confidentMatch('it', items)).toBeNull()
    expect(confidentMatch('quarterly revenue', items)).toBeNull()
  })
})

describe('runAddCommand', () => {
  it('still confirms locally when marking the stack setup fails', async () => {
    const stack = {
      browse: async () => [item('a', 'Sales')],
      subscribe: async () => undefined,
      markStackSetup: async () => {
        throw new Error('down')
      },
    }
    expect(await runAddCommand(stack, 'add Sales')).toBe(addedReply('Sales'))
  })
})
