import type { ConnectionCard, ConnectionOffer } from './api'

const agentName = (card: ConnectionCard) => card.agent_name ?? 'This agent'

export const cardTitle = (card: ConnectionCard): string => {
  switch (card.kind) {
    case 'connect':
      return `Connect ${card.name}`
    case 'attach':
    case 'ready':
    case 'not_in_agent':
      return `${card.name} is connected`
    case 'request_access':
      return card.admin
        ? card.href
          ? `${card.name} isn’t ready for chats yet`
          : `${card.name} isn’t shared with you yet`
        : `${card.name} needs an admin’s OK`
    case 'requested':
      return `Access to ${card.name} requested`
    case 'not_registered':
      return `${card.name} isn’t set up in Agnes`
  }
}

export const cardState = (card: ConnectionCard): string => {
  switch (card.kind) {
    case 'connect':
      return 'Not connected'
    case 'attach':
    case 'ready':
    case 'not_in_agent':
      return 'Connected'
    case 'request_access':
      return card.admin
        ? card.href
          ? 'Not ready yet'
          : 'Not shared with you'
        : 'Needs an admin’s OK'
    case 'requested':
      return 'Access requested'
    case 'not_registered':
      return 'Not set up'
  }
}

export const cardDetail = (card: ConnectionCard): string => {
  switch (card.kind) {
    case 'connect':
      return card.attach
        ? `Sign in with your own account. ${agentName(card)} then uses it right away.`
        : 'Sign in with your own account, then come back to this chat.'
    case 'attach':
      return `${agentName(card)} doesn’t use it yet.`
    case 'ready':
      return card.owner ? `${agentName(card)} can use it.` : 'Your account is connected.'
    case 'not_in_agent':
      return `${agentName(card)} doesn’t use it. Only its owner can add it.`
    case 'request_access':
      return card.admin
        ? card.href
          ? 'Chats work without your admin rights. Check its Member Access and tools, then come back to this chat.'
          : 'Chats work without your admin rights, so you need access like everyone else.'
        : 'An admin limited it to other groups.'
    case 'requested':
      return 'An admin decides in their Inbox. You get a notice when they do.'
    case 'not_registered':
      return card.admin
        ? 'Add it in MCP sources, then come back to this chat.'
        : 'Only an admin can add a new connection.'
  }
}

export const offerState = (offer: ConnectionOffer, agentName: string, mine = false): string => {
  if (offer.attached && !mine) return `${agentName} already uses it`
  switch (offer.state) {
    case 'connected':
      return 'Connected'
    case 'sign_in_needed':
      return mine ? 'Not connected yet' : 'Sign in with your own account'
    case 'no_access':
      return 'Needs an admin’s OK'
    case 'requested':
      return 'Access requested'
  }
}
