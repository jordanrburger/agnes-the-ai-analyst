import { StatusMark } from '../../patterns'
import { conversionMark } from './uploadConversion'

export const ConversionMark = ({ status }: { status: string | null | undefined }) => {
  const mark = conversionMark(status)
  return mark ? <StatusMark tone={mark.tone} label={mark.label} /> : null
}
