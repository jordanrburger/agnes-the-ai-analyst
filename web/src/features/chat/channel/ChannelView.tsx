import { ChannelBody } from './ChannelBody'
import type { ChannelViewProps } from './ChannelView.types'

export type { ChannelViewProps } from './ChannelView.types'

export const ChannelView = (props: ChannelViewProps) => (
  <ChannelBody key={props.channelId} {...props} />
)
