import { Button } from '@keboola/design'
import { StateView } from '../../../patterns'
import { reasonText } from './channelCopy'

const MISSING = new Set(['channel_not_found', 'thread_not_found', 'not_a_member'])

export const LockedView = ({ code, onLeave }: { code: string; onLeave: () => void }) => (
  <StateView
    state={MISSING.has(code) ? 'not_found' : 'blocked'}
    message={reasonText(code)}
    action={
      <Button variant="secondary" size="small" onClick={onLeave}>
        Back to chat
      </Button>
    }
  />
)
