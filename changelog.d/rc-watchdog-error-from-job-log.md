### Internal

- The RC watchdog reads a failed job's error text from the job log when the token cannot read its check-run annotations (a fine-grained personal access token has no Checks permission, so a failure in the fleet repository used to reach Slack as "the error text could not be read"). The log is fetched from the location GitHub redirects to without sending the token there.
