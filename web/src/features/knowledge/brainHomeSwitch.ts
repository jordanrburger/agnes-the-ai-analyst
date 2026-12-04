import type { Bootstrap } from '../../bootstrap'

export const brainHomeOn = (bootstrap: Pick<Bootstrap, 'switches'>) =>
  bootstrap.switches?.knowledge === true && bootstrap.switches?.brain_home === true
