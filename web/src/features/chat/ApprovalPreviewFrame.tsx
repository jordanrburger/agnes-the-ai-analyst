export const ApprovalPreviewFrame = ({ html }: { html: string }) => (
  <iframe
    title="Preview of the page"
    sandbox=""
    referrerPolicy="no-referrer"
    srcDoc={html}
    className="tw:block tw:h-72 tw:w-full tw:rounded-md tw:border-0 tw:bg-white"
  />
)
