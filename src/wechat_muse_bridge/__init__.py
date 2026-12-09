"""wechat-muse-bridge: connect a Muse personal assistant to WeChat.

Core bridge is MIT-licensed and free forever. Pro features run on a 60-day
trial, then CNY 10/month or CNY 99 lifetime. See README for details.
"""

from .ilink import IlinkClient, IlinkConfig, IlinkError, QrStatus
from .license import LicenseManager
from .queue import MessageQueue, QueuedMessage

__version__ = "1.7.0"
__all__ = [
    "IlinkClient", "IlinkConfig", "IlinkError", "QrStatus",
    "LicenseManager", "MessageQueue", "QueuedMessage", "__version__",
]
