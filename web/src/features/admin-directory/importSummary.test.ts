import { describe, expect, it } from 'vitest'
import { csvRecords, importBody } from './importFile'
import { namedPeople } from './importSummary'
import { directoryFailure, decideFailure, serverMessage } from './api'
import { ApiError } from '../../api/errors'

describe('namedPeople', () => {
  it('says and N more when the list is cut', () => {
    expect(namedPeople(['a@x', 'b@x', 'c@x', 'd@x'], 7, 3)).toBe('a@x, b@x, c@x and 4 more people')
    expect(namedPeople(['a@x'], 1, 3)).toBe('a@x')
  })
})

describe('importBody', () => {
  it('leaves an empty file to the server rule instead of refusing it with its own text', () => {
    expect(importBody('empty.csv', 'email,name\n', new Date(0)).rows).toEqual([])
    expect(importBody('empty.csv', '', new Date(0)).rows).toEqual([])
    expect(csvRecords('')).toEqual([])
  })
})

describe('server messages', () => {
  const refusal = (code: string, message: string) =>
    new ApiError('409', 409, [], { error: code, message })

  it('shows the message the server gives', () => {
    expect(serverMessage(refusal('x', 'the proposed manager is not an email address'))).toBe(
      'the proposed manager is not an email address',
    )
    expect(directoryFailure(refusal('x', 'the proposed manager is not an email address'))).toBe(
      'The proposed manager is not an email address.',
    )
  })

  it('does not replace the reason an Apply failed with generic advice', () => {
    expect(
      decideFailure(
        refusal('correction_not_applicable', 'the proposed manager is not an email address'),
      ),
    ).toBe('The proposed manager is not an email address.')
  })
})
