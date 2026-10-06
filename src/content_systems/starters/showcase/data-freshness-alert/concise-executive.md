# Pilot a daily data-freshness alert

Stale dashboards cost us trust. We ask you to approve a seven-day pilot of a daily freshness alert for 12 datasets.

## What freshness means

Freshness is the age of the newest data in a dataset. Stale data reaches dashboards unseen, and people decide on old numbers. We expect all 12 datasets to load by 09:00.

## How the alert works

The alert needs no new work from analysts. It checks 12 datasets at 09:00 and allows a 30-minute grace period. After that, it messages the named recipients about any late dataset.

## How to set it up

Setup is a one-person task:

1. Set the deadline to 09:00 and the grace period to 30 minutes.
2. Name the recipients.
3. Send a test alert.
4. Check the delivery log.

## Warning

Risk: false alarms during planned maintenance. Suppress alerts for the maintenance window. An alert signals lateness, not data loss, so do not escalate on the alert alone.

## Pilot results

The alert works, with one fix needed. Over seven days it sent six alerts. Four caught real late loads, and two fired during planned maintenance and need suppression. Half of all alerts arrived within two minutes.

| Measure | Result |
|---|---|
| Data sets watched | 12 |
| Checks made | 84 |
| Alerts sent | 6 |
| Real late loads | 4 |
| Alerts during planned maintenance | 2 |
| Median delivery time | 2 minutes |
