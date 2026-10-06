# Pilot a daily data-freshness alert

This article explains a small pilot: a daily alert that tells a team when its data arrives late. It also shows how to set the alert up.

## What freshness means

Freshness is how recently a dataset received new data. A dataset is one table of data that a dashboard reads. A dashboard is a page of charts. A dataset is stale when its newest data is older than it should be. For example, a sales dataset that still shows Monday on Tuesday afternoon is stale.

Stale data matters because a chart cannot tell you its data is old. It looks as confident as a fresh one. In this pilot the team watches 12 datasets. Each one must load by 09:00. That time is the deadline.

## How the alert works

The alert compares the newest data of each dataset with the deadline. It runs at 09:00 and checks all 12 datasets. A grace period is extra time after the deadline before the alert fires. Here the grace period is 30 minutes.

For example, a dataset that loads at 09:12 stays quiet, because it arrives inside the grace period. A dataset that is still empty at 09:30 triggers the alert. A recipient is a person who gets the message. Each message names the late dataset.

## How to set it up

Setup is a short list of steps:

1. Open the alert settings and set the deadline to 09:00.
2. Set the grace period to 30 minutes.
3. Add each recipient by email address.
4. Press Send test. This sends a sample alert, so you can see what recipients will see.
5. Open the delivery log. This log lists every message the system sent and whether it arrived.

## Warning

Suppression pauses the alert for a time you choose. Use it during planned maintenance, when late data is normal. For example, if you upgrade the database overnight, the load runs late, and the alert would fire for no reason.

An alert is a sign of lateness, not proof of data loss. Data that arrives late still exists and still loads.

## Pilot results

The pilot ran for seven days. A check is one look at one dataset, so 12 datasets over seven days make 84 checks. The alert sent six messages. Four pointed to real late loads. Two came during planned maintenance, which suppression would have silenced. Half of all alerts arrived within two minutes.

| Measure | Result |
|---|---|
| Data sets watched | 12 |
| Checks made | 84 |
| Alerts sent | 6 |
| Real late loads | 4 |
| Alerts during planned maintenance | 2 |
| Median delivery time | 2 minutes |
