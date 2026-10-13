### Internal

- Every React page and island shows its toasts through one `toast` helper on the design-system Toaster, mounted once by the shell; the page-local toast stack is gone and a lint rule refuses a second one (#3333).
