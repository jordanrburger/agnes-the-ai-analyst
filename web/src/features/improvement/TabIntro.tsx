import { AppLink } from '../../patterns'
import { REVIEW_GUIDE_PATH } from './paths'

export const TabIntro = ({ text }: { text: string }) => (
  <>
    {text} <AppLink href={REVIEW_GUIDE_PATH}>How review works</AppLink>
  </>
)
