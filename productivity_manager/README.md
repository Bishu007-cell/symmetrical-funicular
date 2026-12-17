# NexusFlow — Personal Productivity, Notes, Task & Reminder Management System

A local-first, offline-capable Personal Productivity and Life Management System built with **Python 3.11+**, **Flask**, **SQLite (SQLAlchemy)**, **APScheduler**, and **Bootstrap 5** (vendored locally for 100% offline use and optimized for both desktop and mobile viewports).

---

## Features

- **Executive Dashboard**: Real-time SQLite KPIs, today's/overdue/upcoming tasks, pending reminders, active projects, recent notes, activity timeline, weekly progress Chart.js visualization, and quick-action bar.
- **Smart Notes & Voice Notes**: Plain text, Markdown (sanitized), folders, tags, color labels, pinning, favorites, archiving, trash & recovery, debounced autosave, image previews, document attachments, and browser `MediaRecorder` voice recordings with optional offline transcription (`faster-whisper` / `SpeechRecognition`).
- **Task Management & Time Tracker**: Priorities (`Critical`, `High`, `Medium`, `Low`), statuses (`Inbox`, `Not Started`, `In Progress`, `On Hold`, `Waiting`, `Completed`, `Cancelled`), views (`All`, `My Day`, `Inbox`, `Upcoming`, `Overdue`, `Priority`, `Completed`), List & drag-and-drop Kanban Board, subtasks checklist, change history, and start/pause/resume/stop/manual task timers.
- **Projects & Milestones**: Real task + milestone progress calculation, linked notes, contacts, and activity history.
- **Persistent Reminder Engine**: Single controlled `APScheduler` background job backed by SQLite, supporting one-time and recurring reminders (`daily`, `weekly`, `monthly`, `yearly`, `custom`), snooze, dismiss, complete, deduplicated notification history, in-app bell dropdown, Web Notification API, and Web Audio API chime.
- **Personal Calendar**: Daily, Weekly, and Monthly views aggregating custom events, task deadlines, reminders, meetings, and project milestones.
- **Daily Journal, Meetings, Goals & Habits, Contacts**: Structured daily reflections, meeting notes with one-click action-item-to-task conversion, goal progress + habit streak tracking, and personal contact directory.
- **Global Search & Activity History**: Cross-module search with category, tag, and date filters (`Ctrl+K`) plus Quick Capture (`Alt+N`).
- **Backup, Restore & Security**: Transaction-safe SQLite `backup()` API + storage `.zip` archiving, SHA-256 checksum & integrity verification, automatic daily backups, JSON export, CSRF protection, secure file uploads, and optional local PIN lock.
- **Mobile-Optimized UI**: Responsive Bootstrap 5 layout with mobile offcanvas drawer and bottom navigation bar.

---

## Quick Start

1. **Navigate to the project directory**:
   ```bash
   cd productivity_manager
   ```

2. **Create and activate a Python virtual environment** (Python 3.11+):
   - **Windows (PowerShell)**:
     ```powershell
     python -m venv .venv
     .\.venv\Scripts\Activate.ps1
     ```
     *(If PowerShell blocks script execution, run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` first, or use Command Prompt below.)*
   - **Windows (Command Prompt)**:
     ```cmd
     python -m venv .venv
     .venv\Scripts\activate.bat
     ```
   - **Linux / macOS**:
     ```bash
     python3 -m venv .venv
     source .venv/bin/activate
     ```

3. **Install dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

4. **Launch the application**:
   ```bash
   python app.py
   ```
   - On Windows, you can also double-click `run.bat`.
   - On Linux/macOS, run `./run.sh`.

5. The app initializes `instance/productivity.db`, starts the reminder scheduler, recovers your previous state, and opens **http://127.0.0.1:5000** in your default browser.

*(To deactivate the virtual environment later, run `deactivate`.)*

---

## Running Tests

```bash
pytest -v
```

Tests verify:
- Restart state recovery and SQLite data persistence
- Reminder persistence, deduplication, and recurrence advancement
- Secure attachment upload and download
- Transaction-safe backup creation, verification, and full restore
