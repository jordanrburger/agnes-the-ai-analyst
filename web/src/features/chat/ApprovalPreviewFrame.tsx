const PAGE_CSP =
  '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; img-src data:; font-src data:">'

export const ApprovalPreviewFrame = ({ html }: { html: string }) => (
  <iframe
    title="Preview of the page"
    sandbox=""
    referrerPolicy="no-referrer"
    srcDoc={PAGE_CSP + html}
    className="tw:block tw:h-72 tw:w-full tw:rounded-md tw:border-0 tw:bg-white"
  />
)
