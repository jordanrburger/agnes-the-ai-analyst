import { describe, expect, it } from 'vitest'
import {
  actsAsWords,
  ownerNotConnectedWords,
  reachLine,
  sharedReachWords,
  reachWords,
  VIEWER_REACH,
} from './reachWords'

describe('reach sentences', () => {
  it('fills the shared templates with the owner and the service', () => {
    expect(reachWords('viewer', 'Dana', true)).toBe(VIEWER_REACH)
    expect(reachWords('owner', 'Dana', true)).toBe('anything Dana can reach')
    expect(reachWords('owner', 'Dana', false)).toBe('Dana’s access')
    expect(reachWords('owner', 'James', false)).toBe('James’ access')
    expect(actsAsWords('Keboola', 'Dana')).toBe(
      'Keboola uses Dana’s account: anything you change through this agent happens under Dana’s account.',
    )
    expect(ownerNotConnectedWords('Keboola', 'Dana')).toBe(
      'Keboola isn’t connected on Dana’s side, so runs that need it fail.',
    )
  })

  it('tells someone an agent is shared with that it uses their own access', () => {
    expect(sharedReachWords('owner', 'Dana', false)).toBe('your access, within what Dana attached')
    expect(sharedReachWords('owner', 'Dana', true)).toBe('anything you and Dana can both reach')
    expect(sharedReachWords('viewer', 'Dana', false)).toBe('sign in as you')
  })

  it('names the areas one access kind covers on one line', () => {
    expect(reachLine(['Data', 'Files'], reachWords('owner', 'Dana', false))).toBe(
      'Data and files: Dana’s access',
    )
    expect(reachLine(['Data', 'Files', 'Skills'], 'your access')).toBe(
      'Data, files and skills: your access',
    )
    expect(reachLine(['Connections'], VIEWER_REACH)).toBe('Connections: sign in as you')
  })
})
