export function SubmissionsPagination({
  total,
  limit,
  skip,
  itemCount,
  onPrev,
  onNext,
}: {
  total: number
  limit: number
  skip: number
  itemCount: number
  onPrev: () => void
  onNext: () => void
}) {
  const first = total ? skip + 1 : 0
  const last = skip + itemCount
  const pages = Math.max(1, Math.ceil(total / limit))
  const currentPage = Math.floor(skip / limit) + 1
  return (
    <div className="subs-paging">
      <div>
        Showing {first}–{last} of {total}
      </div>
      <div>
        {skip > 0 ? (
          <button type="button" className="subs-sort" onClick={onPrev}>
            ‹ Prev
          </button>
        ) : (
          <span className="disabled" aria-disabled="true">
            ‹ Prev
          </span>
        )}{' '}
        page {currentPage} of {pages}{' '}
        {currentPage < pages ? (
          <button type="button" className="subs-sort" onClick={onNext}>
            Next ›
          </button>
        ) : (
          <span className="disabled" aria-disabled="true">
            Next ›
          </span>
        )}
      </div>
    </div>
  )
}
