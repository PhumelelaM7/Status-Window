# Dev Log

## 13 Nov 2026: Security housekeeping and a sneaky OneDrive bug

**Goal:** stop tracking `.env` in Git and rotate the leaked secrets.

**What went wrong:**
- `IndentationError` in `quests/views.py` and `goals/views.py`: the points block was indented one level too deep.
- `No module named 'dotenv'`: I was running global Python instead of the project venv.
- `OSError: [Errno 22] Invalid argument` on files that existed: the project lives in OneDrive, which had made files "online-only".

**Fixes:**
- Dedented the points blocks.
- Activated the venv before running `manage.py`.
- Set the project folder to "Always keep on this device" (long term: move projects out of OneDrive).
- Added `.env` to `.gitignore` and ran `git rm --cached .env`.

**Lessons:** read tracebacks from the bottom, check which Python is running, keep dev projects out of cloud-sync folders, and never commit secrets.