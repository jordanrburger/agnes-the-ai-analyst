import { factsScopeLine, type FactsScope } from './factsScope'

export const FactsScopeLine = ({ scope }: { scope: FactsScope }) => (
  <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{factsScopeLine(scope)}</p>
)
