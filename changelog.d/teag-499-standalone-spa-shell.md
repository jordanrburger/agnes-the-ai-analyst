### Internal

- With client navigation on, the web app's page documents are standalone templates (`spa_document.html`, `spa_document_bare.html`) instead of extending the Jinja `base_ds.html` / `base_login.html` chrome, so the Jinja bases can be deleted when the switch retires (TEAG-499). Pages look the same.
