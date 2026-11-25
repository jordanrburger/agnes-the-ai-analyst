import { describe, expect, it } from 'vitest'
import { paneContent } from './paneContent'

const ORIGIN = 'http://localhost'

describe('paneContent', () => {
  it('chooses the mention panel for a mention with a thread link', () => {
    const content = paneContent(
      {
        kind: 'artifact_mention',
        url: 'https://reader.example.com/p/s/review#rv-thread-th_1',
        frame_url: null,
        target_id: 'a1',
      },
      [],
      ORIGIN,
    )
    expect(content).toMatchObject({ kind: 'panel', panel: { name: 'mention', threadId: 'th_1' } })
  })

  it('chooses the share panel for a share', () => {
    expect(
      paneContent(
        {
          kind: 'artifact_share',
          url: 'https://reader.example.com/p/s',
          frame_url: null,
          target_id: 'a1',
        },
        [],
        ORIGIN,
      ),
    ).toMatchObject({ kind: 'panel', panel: { name: 'share', artifactId: 'a1' } })
  })

  it('keeps the summary for a mention it cannot place in a thread', () => {
    expect(
      paneContent(
        { kind: 'artifact_mention', url: null, frame_url: null, target_id: 'a1' },
        [],
        ORIGIN,
      ),
    ).toEqual({ kind: 'summary' })
  })

  it('still frames an embeddable older page', () => {
    expect(
      paneContent(
        {
          kind: 'store_submission',
          url: '/admin/store/submissions',
          frame_url: '/admin/store/submissions?embedded=1',
          target_id: 's1',
        },
        [],
        ORIGIN,
      ),
    ).toEqual({ kind: 'framed', src: '/admin/store/submissions?embedded=1' })
  })

  it('chooses the shared-with-you view for an agent shared with the reader', () => {
    expect(
      paneContent(
        {
          kind: 'agent_shared_with_you',
          url: '/agents?open=ag1',
          frame_url: null,
          target_id: 'ag1',
        },
        [{ path: '/agents', spa: true, app_screen: true }],
        ORIGIN,
      ),
    ).toEqual({ kind: 'panel', panel: { name: 'agent_shared', agentId: 'ag1' } })
  })

  it('never opens a full app screen inside the pane', () => {
    expect(
      paneContent(
        { kind: 'artifact_watch', url: '/agents?open=ag1', frame_url: null, target_id: 'ag1' },
        [{ path: '/agents', spa: true, app_screen: true }],
        ORIGIN,
      ),
    ).toEqual({ kind: 'summary' })
  })

  it('frames a full app screen the server can embed', () => {
    expect(
      paneContent(
        {
          kind: 'artifact_watch',
          url: '/artifacts/a1#rv-thread-t1',
          frame_url: '/artifacts/a1?embedded=1#rv-thread-t1',
          target_id: 'a1',
        },
        [{ path: '/artifacts/{artifact_id}', spa: true, app_screen: true }],
        ORIGIN,
      ),
    ).toEqual({ kind: 'framed', src: '/artifacts/a1?embedded=1#rv-thread-t1' })
  })

  it('still renders an ordinary page natively', () => {
    expect(
      paneContent(
        { kind: 'artifact_watch', url: '/artifacts/a1', frame_url: null, target_id: 'a1' },
        [{ path: '/artifacts/{id}', spa: true }],
        ORIGIN,
      ),
    ).toEqual({ kind: 'native', href: '/artifacts/a1', stylesheets: [] })
  })
})
