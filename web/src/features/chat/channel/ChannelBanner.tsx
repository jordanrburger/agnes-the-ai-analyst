import { Note } from '../../../patterns'
import type { StatusBanner } from './channelCopy'

export const ChannelBanner = ({ banner }: { banner: StatusBanner }) => (
  <Note tone={banner.tone}>{banner.text}</Note>
)
