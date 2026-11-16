# Power BI Pro trial without a charge afterwards

An E3 tenant has no Power BI Pro. Every Microsoft trial turns into a paid
subscription when it ends unless recurring billing is switched off, so the order and
the switch-off belong to one step.

1. In the isolated browser (`$SP/browser.sh`), signed in as the Global Admin:
   `https://admin.cloud.microsoft/?#/catalog` → the **Power BI** card → *Try for free*.
   The first panel shows Power BI Pro, 25 licences, one month, €0.
2. *Next* leads to "Trial renewal settings": this is the paid subscription that would
   start after the trial. Set **1 licence, 1 month, Pay monthly** (the default is one
   year paid yearly). If the switch-off in step 4 failed, this caps the damage at one
   month for one licence.
3. The user clicks *Place order*: it accepts the Microsoft Customer Agreement and uses
   the card on the billing profile (SharePoint skill, rule 3).
4. Right away: Billing → *Your products* → *Power BI Pro* → *Edit recurring billing* →
   *Cancel on expiration* → *Save*. A second dialog, "Cancel subscription on
   expiration?", needs *Yes*; without it nothing is saved.
5. Reload the product page. It must say **Recurring billing: Expires on <date>**. Record
   the subscription ID and the end date.

The skuId for licence commands is `pro_sku` in `common.sh`
(`subscribedSkus`, `skuPartNumber` `POWER_BI_PRO`).

## Extending the trial

A trial can be extended once, by 30 days, for free: *Your products* → *Power BI Pro*
→ *Extend trial end date* → *Extend trial*. Auto mode refuses the last click as a
transaction, so open the dialog and let the user click it. The link stays on the
page afterwards; check the new date in the page text ("Your free trial will expire
on …") or in Graph `directory/subscriptions` (`nextLifecycleDateTime`), then update
`licences[].ends` and `extension_used` in the spec. Recurring billing stays
"Cancel on expiration".
