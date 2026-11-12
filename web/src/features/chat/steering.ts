import type { components } from '../../api/schema'

export type SteeringOutcome = components['schemas']['SteeringOutcome']

export const mergeSteering = (
  current: SteeringOutcome | undefined,
  next: SteeringOutcome,
): SteeringOutcome =>
  current?.status === 'delivered' ||
  current?.status === 'rejected' ||
  (current?.status === 'unconfirmed' && next.status === 'requested')
    ? current
    : next

export const steeringCopy = (outcome: SteeringOutcome): string => {
  switch (outcome.status) {
    case 'delivered':
      return 'Update delivered to this answer'
    case 'rejected':
      return 'Update not delivered. Send a new follow-up if you still need this change.'
    case 'unconfirmed':
      return 'Update delivery not confirmed. Check the answer before sending it again.'
    default:
      return 'Update requested — delivery not confirmed yet'
  }
}
