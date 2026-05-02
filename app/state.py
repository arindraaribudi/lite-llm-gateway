import asyncio

# Shared lock used by both the logger callback (writes) and S3 sync worker (rotates).
# Both modules import this same object so they coordinate on the same lock instance.
log_file_lock: asyncio.Lock = asyncio.Lock()
