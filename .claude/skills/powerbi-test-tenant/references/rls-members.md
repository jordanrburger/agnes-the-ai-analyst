# RLS role members

The Fabric API creates the roles and their filters from the spec but drops the role
members, and the Power BI REST API has no call to set them on a shared-capacity
model. Add them in the service, the way a client does after publishing a `.pbix`.
In the isolated browser, signed in as the Global Admin or the workspace creator, per
model:

```bash
MODEL=pbi-finance PBI_SCRIPTS=$S .venv/bin/python $SP/cdp.py < $S/rls-members.cdp
```

It opens the workspace list, the model's row → *More options* → *Security* (the direct
`/datasets/<id>/rls` URL fails with "Failed to get access request info"), adds every
member the spec lists for each role (a user by UPN, a group by name) and clicks
*Save* per role (switching roles with unsaved changes opens an "Unsaved changes to
RLS" dialog). Then it reloads and prints `<role>: <member> ok|MISSING`.

It never removes a member. A member the spec does not list shows up as a `FAIL` in
`verify.py` (scanner check); remove it on the same Security page.
