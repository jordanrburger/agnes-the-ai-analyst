import { describe, expect, it, vi } from 'vitest'
import { clock, closeText, endText, messageFor, statusText, timerText } from './voiceCopy'
import { parsePresenceFrame, phoneViewFrom } from './voicePresence'
import { createVoiceRefresh } from './voiceRefresh'
import { participantsFrom, isCoDrive } from './participants'

describe('voice copy', () => {
  it('maps error codes, microphone errors and the server message', () => {
    expect(messageFor({ code: 'line_busy' })).toBe('The line is busy, try again in a few minutes')
    expect(messageFor({ name: 'NotAllowedError' })).toMatch(/Microphone access is blocked/)
    expect(messageFor({ name: 'NotFoundError' })).toBe('No microphone was found')
    expect(messageFor({ code: 'unknown', serverMessage: 'Because' })).toBe('Because')
    expect(messageFor({})).toBe('The call could not be connected')
  })

  it('names end reasons and close codes', () => {
    expect(endText('ended', 'allowance_exhausted')).toBe(
      'Call ended: the time for this call ran out',
    )
    expect(endText('failed', null)).toBe('The call dropped')
    expect(endText('ended', null)).toBe('Call ended')
    expect(closeText(4403, 'ringing')).toBe('The call was refused')
    expect(closeText(1006, 'on_call')).toBe('The connection was lost')
    expect(closeText(1000, 'on_call')).toBe('Call ended')
    expect(closeText(1006, 'ringing')).toBe('The call could not be connected')
  })

  it('words the call states and the timer', () => {
    const base = { channel: 'browser', endText: null, connectedAt: 1000, duration: null } as const
    expect(statusText({ ...base, phase: 'ringing' })).toBe('Calling…')
    expect(statusText({ ...base, phase: 'on_call' })).toBe('On a call')
    expect(statusText({ ...base, channel: 'phone', phase: 'ringing' })).toBe(
      'Phone call connecting…',
    )
    expect(statusText({ ...base, channel: 'phone', phase: 'on_call' })).toBe('On a phone call')
    expect(timerText({ ...base, phase: 'on_call' }, 66_000)).toBe('1:05')
    expect(clock(3_725_000)).toBe('1:02:05')
  })
})

describe('voice presence', () => {
  it('parses a voice_call frame and ignores others', () => {
    expect(parsePresenceFrame({ type: 'voice_call', call_id: 'c1', state: 'ended' })?.callId).toBe(
      'c1',
    )
    expect(parsePresenceFrame({ type: 'other', call_id: 'c1' })).toBeNull()
    expect(parsePresenceFrame({ type: 'voice_call' })).toBeNull()
  })

  it('keeps the name and start of the same phone call across updates', () => {
    const first = phoneViewFrom(
      { call_id: 'c1', channel: 'phone', state: 'connected', agent_name: 'Ada' },
      null,
      5000,
    )
    const next = phoneViewFrom({ call_id: 'c1', channel: 'phone', state: 'connected' }, first, 9000)
    expect(next.name).toBe('Ada')
    expect(next.connectedAt).toBe(5000)
  })
})

describe('refresh after a call', () => {
  const frame = (chatSessionId: string | null, state = 'ended') => ({
    callId: 'c1',
    channel: 'browser',
    state,
    connectedAt: null,
    endReason: null,
    agentSlug: null,
    chatSessionId,
  })

  it('refreshes at once when idle and waits for the turn to end otherwise', async () => {
    let busy = true
    const refresh = vi.fn(async () => true)
    const voice = createVoiceRefresh({
      currentChatId: () => 'chat',
      turnInFlight: () => busy,
      refresh,
    })
    expect(voice.onVoiceFrame(frame('other'))).toBe(false)
    expect(voice.onVoiceFrame(frame('chat', 'rejected'))).toBe(false)
    expect(voice.onVoiceFrame(frame('chat'))).toBe(false)
    expect(voice.isPending()).toBe(true)
    busy = false
    expect(voice.onTurnEnd()).toBe(true)
    await Promise.resolve()
    await Promise.resolve()
    expect(refresh).toHaveBeenCalledWith('chat')
    expect(voice.isPending()).toBe(false)
  })
})

describe('co-presence', () => {
  it('reads the roster from a session_participants frame', () => {
    const roster = participantsFrom({
      type: 'session_participants',
      participants: [{ email: 'a@x.test' }],
    })
    expect(roster).toEqual([{ email: 'a@x.test' }])
    expect(isCoDrive(roster ?? [])).toBe(true)
    expect(isCoDrive([])).toBe(false)
    expect(participantsFrom({ type: 'pong' })).toBeNull()
  })
})
