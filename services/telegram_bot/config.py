"""
Configuration for the Telegram notification bot.

All values loaded from environment variables - no hardcoded defaults for secrets.
"""

import os

# Telegram Bot API token (required)
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")

# Verification code settings
CODE_LENGTH = 6
CODE_TTL_SECONDS = 600  # 10 minutes
CODE_ISSUE_ATTEMPTS = 5
MAX_REDEEM_ATTEMPTS = 5
REDEEM_WINDOW_SECONDS = 600

# Telegram polling
POLL_TIMEOUT_SECONDS = 30
POLL_ERROR_RETRY_SECONDS = 5

# Send API
MAX_MESSAGE_LENGTH = 4096
MAX_CAPTION_LENGTH = 1024

# Script execution (for /status run buttons)
SCRIPT_TIMEOUT_SECONDS = 60
