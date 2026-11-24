import { act, cleanup, render, screen, waitFor } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { StrictMode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { holdForFrame, settleFrame, useAfterFrame } from '../../afterFrame'
import { createApiClient } from '../../api/client'
import { dropGateAnswer, earlyFrame, leaveEarlyFrame, type EarlyFrame } from '../../artifactOpen'
import { ArtifactFrame, type PreparedFrame } from '../../patterns/ArtifactFrame'
import { ViewerPage } from '../../patterns/ViewerPage'
import { ENTITY_CHECKS } from '../../routeGate'
import { viewerApi } from './api'
import { adoptEarlyFrame, matchEarlyFrame, spareEarlySrc, takeSnapshot } from './earlyFrame'
import { READING_FRAME_SANDBOX } from './frames'

const SCRIPT = readFileSync(
  join(__dirname, '../../../../app/web/templates/_artifact_open_frame.html'),
  'utf8',
)
  .replace(/<\/?script>/g, '')
  .replace(/\{\{.*?\}\}/g, 'false')

const SRC = 'https://reader.example/p/s/v/3/embed?c=k&view=1'
const HERE = { search: '', hash: '' }
const proto = Element.prototype as { moveBefore?: unknown }

function prepare(contents = false): EarlyFrame {
  const script = document.createElement('script')
  document.body.append(script)
  vi.spyOn(document, 'currentScript', 'get').mockReturnValue(script)
  Object.assign(window, {
    __agnesArtifactOpen: {
      artifact: 'a1',
      identity: 'me',
      url: 'http://localhost/api/artifacts/a1?include=viewer',
      response: Promise.resolve(null),
      reading: true,
      hash: '',
      frame: {
        version: 3,
        lang: null,
        src: SRC,
        ticket: 't',
        contents,
        title: 'Report, version 3',
      },
    },
  })
  new Function(SCRIPT)()
  const slot = document.createElement('div')
  slot.className = 'artifact-open'
  document.body.append(slot)
  earlyFrame()!.place(slot)
  return earlyFrame()!
}

function say(early: EarlyFrame, data: unknown, origin = 'null') {
  act(() => {
    window.dispatchEvent(
      new MessageEvent('message', { data, origin, source: early.iframe!.contentWindow }),
    )
  })
}

const asProp = (early: EarlyFrame): PreparedFrame => ({
  adopt: (slot) => adoptEarlyFrame(early, slot),
  src: () => spareEarlySrc(early),
})

beforeEach(() => {
  document.cookie = 'agnes_ident=me'
  proto.moveBefore = function (this: Element, node: Node, child: Node | null) {
    this.insertBefore(node, child)
  }
})

afterEach(() => {
  cleanup()
  earlyFrame()?.dispose()
  earlyFrame()?.stop()
  delete window.__agnesArtifactFrame
  delete window.__agnesArtifactOpen
  delete proto.moveBefore
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  vi.useRealTimers()
  document.body.innerHTML = ''
})

describe('early artifact frame', () => {
  it('is adopted once under StrictMode, with no second load', () => {
    const early = prepare()
    const node = early.iframe!
    expect(node.getAttribute('sandbox')).toBe(READING_FRAME_SANDBOX)
    expect(node.referrerPolicy).toBe('no-referrer')
    const load = vi.fn(() => Promise.resolve(null))
    const onFrame = vi.fn()
    const { container, unmount } = render(
      <StrictMode>
        <ArtifactFrame
          title="Report, version 3"
          seed="a1"
          loadKey="3"
          load={load}
          onFrame={onFrame}
          prepared={asProp(early)}
        />
      </StrictMode>,
    )
    expect(container.querySelector('iframe')).toBe(node)
    expect(document.querySelectorAll('iframe')).toHaveLength(1)
    expect(document.querySelector('.artifact-open')).toBeNull()
    expect(onFrame).toHaveBeenLastCalledWith(node)
    expect(load).not.toHaveBeenCalled()
    early.dispose()
    window.dispatchEvent(new Event('pagehide'))
    expect(node.isConnected).toBe(true)
    unmount()
    expect(document.querySelector('iframe')).toBeNull()
    expect(matchEarlyFrame('a1', HERE)).toBeNull()
  })

  it.each([
    ['the move fails', () => Object.assign(proto, { moveBefore: undefined })],
    ['another account is signed in', () => void (document.cookie = 'agnes_ident=other')],
  ])('falls back to a fresh load when %s', async (_name, change) => {
    const early = prepare()
    change()
    const load = vi.fn(() => Promise.resolve('https://reader.example/fresh'))
    const { container } = render(
      <ArtifactFrame title="R" seed="a1" loadKey="3" load={load} prepared={asProp(early)} />,
    )
    await waitFor(() => expect(container.querySelector('iframe')?.src).toContain('/fresh'))
    expect(load).toHaveBeenCalledTimes(1)
    expect(document.querySelectorAll('iframe')).toHaveLength(1)
    expect(early.state).toBe('gone')
  })

  it.each(['sign_in', 'no_access'])('loads afresh once on a prepared gate (%s)', async (reason) => {
    const early = prepare()
    const load = vi.fn(() => Promise.resolve('https://reader.example/fresh'))
    const { container } = render(
      <ArtifactFrame title="R" seed="a1" loadKey="3" load={load} prepared={asProp(early)} />,
    )
    say(early, { type: 'agnes-artifact-embed-gate', reason })
    await waitFor(() => expect(container.querySelector('iframe')?.src).toContain('/fresh'))
    expect(load).toHaveBeenCalledTimes(1)
    expect(screen.queryByText(/sign in on the reader|shared with you/)).toBeNull()
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: { type: 'agnes-artifact-embed-gate', reason: 'no_access' },
          source: container.querySelector('iframe')!.contentWindow,
        }),
      )
    })
    expect(await screen.findByText(/isn’t shared with you/)).toBeTruthy()
    expect(load).toHaveBeenCalledTimes(1)
  })

  it('keeps only the bounded state of the frame, never an action', () => {
    const early = prepare()
    for (const data of [
      { type: 'pub-bridge', present: true, ready: 'yes' },
      { type: 'pub-ready', extra: 'x' },
      { type: 'pub-data-progress' },
      { type: 'pub-navigate', share: 'other' },
      { type: 'pub-app-link', path: '/admin' },
      { type: 'pub-edit', id: '1', old: 'a', new: 'b' },
      { type: 'pub-present-state', active: true },
    ])
      say(early, data)
    say(early, { type: 'pub-data' }, 'https://elsewhere.example')
    expect(takeSnapshot(early)).toEqual({
      bridge: { ready: false },
      ready: true,
      hint: 'pub-data-progress',
    })
  })

  it.each([
    ['an early gate', (early: EarlyFrame) => say(early, { type: 'agnes-artifact-embed-gate' })],
    ['leaving the page', () => void window.dispatchEvent(new Event('pagehide'))],
    ['another artifact', () => leaveEarlyFrame('/artifacts/b2')],
    ['a refused gate', () => leaveEarlyFrame(null)],
    [
      'another account',
      () => {
        document.cookie = 'agnes_ident=other'
        window.dispatchEvent(new Event('focus'))
      },
    ],
  ])('is removed at once by %s', (_name, happen) => {
    const early = prepare()
    leaveEarlyFrame('/artifacts/a1')
    expect(early.state).toBe('waiting')
    happen(early)
    expect(document.querySelector('iframe')).toBeNull()
    expect(matchEarlyFrame('a1', HERE)).toBeNull()
  })

  it.each([null, '50', '333', '9000'])(
    'starts and lands beside Contents at the viewer’s own width (saved %s)',
    (saved) => {
      if (saved) window.localStorage.setItem('viewer-page:lead-width', saved)
      const early = prepare(true)
      const slot = document.querySelector<HTMLElement>('.artifact-open')!
      const { container } = render(
        <ViewerPage
          query={{ data: {}, isPending: false, isError: false } as never}
          bar={() => ({ title: 'Report' })}
          canvas={() => null}
          leading={() => ({ label: 'Contents', body: null })}
          leadingOpen
          onLeadingChange={() => undefined}
          panel={null}
          onPanelChange={() => undefined}
          loading="Loading"
          notFound={null}
        />,
      )
      const lead = container
        .querySelector<HTMLElement>('.viewer-page__lead')!
        .style.getPropertyValue('--viewer-lead-width')
      expect(slot.style.getPropertyValue('--artifact-open-lead')).toBe(lead)
      early.dispose()
      window.localStorage.removeItem('viewer-page:lead-width')
    },
  )

  it('leaves the document its smallest width beside a wide Contents', () => {
    window.localStorage.setItem('viewer-page:lead-width', '480')
    vi.stubGlobal('innerWidth', 800)
    const early = prepare(true)
    const slot = document.querySelector<HTMLElement>('.artifact-open')!
    expect(slot.style.getPropertyValue('--artifact-open-lead')).toBe('440px')
    early.dispose()
    window.localStorage.removeItem('viewer-page:lead-width')
  })

  it('matches only its own artifact, language and section', () => {
    prepare()
    expect(matchEarlyFrame('a1', HERE)).not.toBeNull()
    expect(matchEarlyFrame('b2', HERE)).toBeNull()
    expect(matchEarlyFrame('a1', { search: '?lang=cs', hash: '' })).toBeNull()
    expect(matchEarlyFrame('a1', { search: '', hash: '#intro' })).toBeNull()
  })

  it('without moveBefore spends the prepared address once', async () => {
    delete proto.moveBefore
    const early = prepare()
    expect(early.iframe).toBeNull()
    const load = vi.fn(() => Promise.resolve(null))
    const { container } = render(
      <StrictMode>
        <ArtifactFrame title="R" seed="a1" loadKey="3" load={load} prepared={asProp(early)} />
      </StrictMode>,
    )
    await waitFor(() => expect(container.querySelector('iframe')?.src).toBe(SRC))
    expect(load).not.toHaveBeenCalled()
    expect(spareEarlySrc(early)).toBeNull()
  })
})

describe('the first answer', () => {
  const open = (response: Response) => {
    Object.assign(window, {
      __agnesArtifactOpen: {
        artifact: 'a1',
        identity: 'me',
        url: 'http://localhost/api/artifacts/a1?include=viewer',
        response: Promise.resolve(response),
        reading: false,
      },
    })
  }
  const json = (body: unknown, status = 200, identity = 'me') =>
    new Response(JSON.stringify(body), {
      status,
      headers: { 'Content-Type': 'application/json', 'X-Agnes-Ident': identity },
    })

  it.each([200, 404])('is shared by the gate and the viewer (%s)', async (status) => {
    const fetched = vi.fn(async () => json({ detail: 'gone' }, 404, ''))
    vi.stubGlobal('fetch', fetched)
    open(json({ id: 'a1', detail: 'gone' }, status, status === 200 ? 'me' : ''))
    const api = createApiClient('csrf', 'http://localhost')
    const gate = await ENTITY_CHECKS.artifact!.get(
      api,
      { artifact_id: 'a1' },
      new URLSearchParams(),
    )
    expect(gate.response.status).toBe(status)
    const viewer = viewerApi(api, 'a1').firstArtifact()
    if (status === 200) expect(await viewer).toMatchObject({ id: 'a1' })
    else await expect(viewer).rejects.toMatchObject({ status })
    expect(fetched).toHaveBeenCalledTimes(status === 200 ? 0 : 1)
  })

  it('is never given to a refresh, nor kept past the next gate or five seconds', async () => {
    let title = 0
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => json({ id: 'a1', title: `read ${++title}` })),
    )
    const api = createApiClient('csrf', 'http://localhost')
    const gate = () =>
      ENTITY_CHECKS.artifact!.get(api, { artifact_id: 'a1' }, new URLSearchParams())
    const viewer = viewerApi(api, 'a1')
    await gate()
    expect(await viewer.artifact()).toMatchObject({ title: 'read 2' })
    await gate()
    dropGateAnswer(api)
    expect(await viewer.firstArtifact()).toMatchObject({ title: 'read 4' })
    await gate()
    vi.spyOn(Date, 'now').mockReturnValue(Date.now() + 5_001)
    expect(await viewer.firstArtifact()).toMatchObject({ title: 'read 6' })
  })

  it('of another account is asked again', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => json({ id: 'a1', title: 'mine' })),
    )
    open(json({ id: 'a1', title: 'theirs' }, 200, 'other'))
    const api = createApiClient('csrf', 'http://localhost')
    expect(await viewerApi(api, 'a1').firstArtifact()).toMatchObject({ title: 'mine' })
  })
})

describe('requests held for the frame', () => {
  function Batches() {
    return (
      <p>
        {String(useAfterFrame(1))} {String(useAfterFrame(2))}
      </p>
    )
  }

  it('start in two batches after the frame, a click or four seconds', () => {
    vi.useFakeTimers()
    holdForFrame()
    render(<Batches />)
    expect(screen.getByText('false false')).toBeTruthy()
    act(() => settleFrame())
    expect(screen.getByText('true false')).toBeTruthy()
    act(() => void vi.advanceTimersByTime(300))
    expect(screen.getByText('true true')).toBeTruthy()

    act(() => holdForFrame())
    cleanup()
    render(<Batches />)
    act(() => void window.dispatchEvent(new Event('pointerdown')))
    expect(screen.getByText('true false')).toBeTruthy()
    act(() => void vi.advanceTimersByTime(10_000))

    act(() => holdForFrame())
    cleanup()
    render(<Batches />)
    act(() => void vi.advanceTimersByTime(4_000))
    expect(screen.getByText('true false')).toBeTruthy()
    act(() => void vi.advanceTimersByTime(300))
    expect(screen.getByText('true true')).toBeTruthy()
  })
})
