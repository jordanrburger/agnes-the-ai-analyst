import { lazy, Suspense, type ComponentProps } from 'react'
import { StateView } from '../../patterns/StateView'

const Chart = lazy(() =>
  import('./AnswerChartBody').then((module) => ({ default: module.AnswerChart })),
)

export const AnswerChart = (props: ComponentProps<typeof Chart>) => (
  <Suspense fallback={<StateView state="loading" message="Loading chart…" size="inline" />}>
    <Chart {...props} />
  </Suspense>
)
