import { describe, expect, it } from 'vitest'
import { ApiError } from '../../api/errors'
import {
  EMPTY_DRIVE_FORM,
  NEW_COLLECTION,
  checkConnectStep,
  checkDestinationStep,
  driveConfig,
  driveErrorText,
  driveFolderId,
  driveFormFrom,
  driveStatus,
  readServiceAccountKey,
  scheduleLabel,
  scheduleOptions,
} from './googleDrive'
import type { DriveCell, SourceConnection } from './types'

const ID = '1AbCdEfGhIjKlMnOpQrStUvWxYz_-0123'
const KEY = JSON.stringify({
  type: 'service_account',
  client_email: 'reader@project.iam.gserviceaccount.com',
  private_key: '-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----\n',
})

describe('driveFolderId', () => {
  it.each([
    [`https://drive.google.com/drive/folders/${ID}`, ID],
    [`https://drive.google.com/drive/u/0/folders/${ID}?usp=sharing`, ID],
    [`https://drive.google.com/open?id=${ID}`, ID],
    [`drive.google.com/drive/folders/${ID}`, ID],
    [`  ${ID}  `, ID],
    ['https://example.com/drive/folders/' + ID, null],
    [`https://docs.google.com/document/d/${ID}/edit`, null],
    ['folder', null],
    ['', null],
    ['not a link at all', null],
  ])('reads %s', (input, expected) => {
    expect(driveFolderId(input)).toBe(expected)
  })
})

describe('readServiceAccountKey', () => {
  it('returns the email of a service account key', () => {
    expect(readServiceAccountKey(KEY)).toEqual({ email: 'reader@project.iam.gserviceaccount.com' })
  })

  it.each([
    ['not json'],
    ['[]'],
    [JSON.stringify({ type: 'authorized_user', client_email: 'a@b.c', private_key: 'x' })],
    [JSON.stringify({ type: 'service_account', private_key: 'x' })],
    [JSON.stringify({ type: 'service_account', client_email: 'a@b.c' })],
  ])('refuses %s', (text) => {
    expect(typeof readServiceAccountKey(text)).toBe('string')
  })
})

describe('the form checks', () => {
  const filled = { ...EMPTY_DRIVE_FORM, name: 'Handbook', folder: ID, key: KEY }

  it('accepts a complete first step and refuses each gap', () => {
    expect(checkConnectStep(filled, false)).toBeNull()
    expect(checkConnectStep({ ...filled, name: ' ' }, false)).toMatch(/Name/)
    expect(checkConnectStep({ ...filled, folder: 'nope' }, false)).toMatch(/folder/)
    expect(checkConnectStep({ ...filled, key: '' }, false)).toMatch(/key/)
    expect(checkConnectStep({ ...filled, key: '' }, true)).toBeNull()
    expect(checkConnectStep({ ...filled, key: '{}' }, true)).toMatch(/service account/)
  })

  it('needs a Collection, and a name for a new one', () => {
    expect(checkDestinationStep(filled)).toMatch(/Collection/)
    expect(checkDestinationStep({ ...filled, collection: NEW_COLLECTION })).toMatch(/Name/)
    expect(
      checkDestinationStep({ ...filled, collection: NEW_COLLECTION, newCollection: 'Docs' }),
    ).toBeNull()
    expect(checkDestinationStep({ ...filled, collection: 'c1' })).toBeNull()
  })
})

describe('what is sent to the server', () => {
  it('sends only the connection settings, never the sync record or the key', () => {
    const connection = {
      id: 'c1',
      name: 'Handbook',
      source_type: 'google_drive',
      config: {
        folder_id: ID,
        collection_id: 'col',
        recursive: true,
        schedule: 'every 2h',
        sync: { last_run_at: 'x', last_job_id: 'j' },
      },
    } as unknown as SourceConnection
    const form = { ...driveFormFrom(connection), key: KEY }
    expect(form.schedule).toBe('every 2h')
    expect(driveConfig(form, 'col')).toEqual({
      folder_id: ID,
      collection_id: 'col',
      recursive: true,
      schedule: 'every 2h',
    })
  })
})

it('explains how to recover when the destination is reserved for reader access', () => {
  const code = 'document_source_collection_already_bound'
  expect(driveErrorText(new ApiError(code, 409, [], code))).toContain(
    'Choose another Collection or create a new one.',
  )
})

describe('schedules', () => {
  it('words presets and custom values, and keeps a custom one selectable', () => {
    expect(scheduleLabel('every 6h')).toBe('Every 6 hours')
    expect(scheduleLabel('every 2h')).toBe('Every 2 hours')
    expect(scheduleLabel('every 30m')).toBe('Every 30 minutes')
    expect(scheduleLabel('daily 07:00,13:00')).toBe('Every day at 07:00, 13:00 UTC')
    expect(scheduleLabel('manual')).toBe('Only when I start it')
    expect(scheduleLabel('cron 0 3 * * *')).toBe('Custom schedule')
    expect(scheduleOptions('every 2h').map((o) => o.value)).toContain('every 2h')
    expect(scheduleOptions('manual')).toHaveLength(4)
  })
})

describe('driveStatus', () => {
  const cell = (patch: Partial<DriveCell>): DriveCell => ({
    folder_id: ID,
    recursive: false,
    schedule: 'every 6h',
    deletion_refused: false,
    ...patch,
  })

  it('reads never synced, synced and failed from the sync record', () => {
    expect(driveStatus(undefined)).toBeNull()
    expect(driveStatus(cell({}))).toEqual({
      tone: 'scheduled',
      reason: 'Awaiting first sync result',
    })
    expect(driveStatus(cell({ last_run_at: new Date().toISOString() }))?.tone).toBe('ready')
    expect(driveStatus(cell({ last_run_at: 'x', last_error: 'boom' }))).toEqual({
      tone: 'failed',
      reason: 'Last sync failed',
    })
    expect(driveStatus(cell({ last_error: 'x', deletion_refused: true }))).toEqual({
      tone: 'needs-you',
      reason: 'Sync stopped',
    })
  })
})
