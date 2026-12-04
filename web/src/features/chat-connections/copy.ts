import type { ConnectionCard, ConnectionOffer } from './api'
import { currentBrand } from '../../brand'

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
        ? `${card.name} isn’t shared with you yet`
        : `${card.name} needs an admin’s OK`
    case 'setup_needed':
      return `${card.name} isn’t shared with you yet`
    case 'requested':
      return `Access to ${card.name} requested`
    case 'not_registered':
      return `${card.name} isn’t set up in ${currentBrand().full}`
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
      return card.admin ? 'Not shared with you' : 'Needs an admin’s OK'
    case 'setup_needed':
      return 'Not shared with you'
    case 'requested':
      return 'Access requested'
    case 'not_registered':
      return 'Not set up'
  }
}

export const dismissedState = (card: ConnectionCard): string =>
  card.kind === 'attach' || card.kind === 'not_in_agent'
    ? `${agentName(card)} doesn’t use it`
    : cardState(card)

export const cardDetail = (card: ConnectionCard): string => {
  switch (card.kind) {
    case 'connect':
      return card.attach && card.redirect
        ? `Sign in with your own account. ${agentName(card)} then uses it right away.`
        : card.attach
          ? `Add your own token, then come back to this chat to use it in ${agentName(card)}.`
          : 'Sign in with your own account, then come back to this chat.'
    case 'attach':
      return `${agentName(card)} doesn’t use it yet.`
    case 'ready':
      return card.owner ? `${agentName(card)} can use it.` : 'Your account is connected.'
    case 'not_in_agent':
      return `${agentName(card)} doesn’t use it. Only its owner can add it.`
    case 'request_access':
      return card.admin
        ? 'Chats work without your admin rights, so you need access like everyone else.'
        : 'An admin limited it to other groups.'
    case 'setup_needed':
      return card.admin
        ? 'Chats work without your admin rights. Set up its Member Access and tools, then come back to this chat.'
        : 'Chats work without your admin rights. Resume admin mode to set up its Member Access and tools.'
    case 'requested':
      return 'An admin decides in their Inbox. You get a notice when they do.'
    case 'not_registered':
      return card.admin
        ? 'Add it in MCP sources, then come back to this chat.'
        : 'Only an admin can add a new connection.'
  }
}

export const oauthHint = (card: ConnectionCard): string =>
  `${card.name} can sign people in with their own account, so nobody has to paste a token. Set it up in MCP sources.`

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
