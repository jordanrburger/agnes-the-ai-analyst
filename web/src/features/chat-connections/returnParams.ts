import { sameOriginParent } from '../chat/railBridge'

export const returnParams = () =>
  new URLSearchParams((sameOriginParent() ?? window).location.search)
