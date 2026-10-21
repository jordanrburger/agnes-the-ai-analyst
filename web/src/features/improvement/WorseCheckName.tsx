import { AppLink } from '../../patterns'
import { itemPath } from './paths'
import type { WorseCheck } from './types'

export const WorseCheckName = ({ check }: { check: WorseCheck }) => {
  if (check.role !== 'regression' && check.title) return <>its check “{check.title}”</>
  if (!check.item_id) return <>a neighbouring item’s check</>
  return (
    <>
      the check of neighbouring item{' '}
      <AppLink href={itemPath(check.item_id)}>
        {check.item_title ?? check.title ?? 'the neighbouring item'}
      </AppLink>
    </>
  )
}
