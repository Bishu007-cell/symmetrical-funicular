"""Secure local file storage, validation, and optional offline transcription."""

from __future__ import annotations

import hashlib
import logging
import mimetypes
import uuid
from pathlib import Path

from flask import current_app
from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

logger = logging.getLogger(__name__)


def _allowed_extension(filename: str, allowed: set[str]) -> tuple[bool, str]:
    if "." not in filename:
        return False, ""
    ext = filename.rsplit(".", 1)[1].lower()
    return ext in allowed, ext


def get_storage_dir(category: str) -> Path:
    """Resolve and ensure the target local storage directory."""
    mapping = {
        "attachments": Path(current_app.config["ATTACHMENTS_DIR"]),
        "voice_notes": Path(current_app.config["VOICE_NOTES_DIR"]),
        "images": Path(current_app.config["IMAGES_DIR"]),
        "exports": Path(current_app.config["EXPORTS_DIR"]),
        "backups": Path(current_app.config["BACKUPS_DIR"]),
    }
    target = mapping.get(category, Path(current_app.config["ATTACHMENTS_DIR"]))
    target.mkdir(parents=True, exist_ok=True)
    return target


def save_uploaded_file(
    file_storage: FileStorage,
    category: str = "attachments",
    allowed_extensions: set[str] | None = None,
) -> dict:
    """Validate, hash, and securely save an uploaded file to local storage."""
    if not file_storage or not file_storage.filename:
        raise ValueError("No file provided.")

    original_name = secure_filename(file_storage.filename)
    if not original_name:
        raise ValueError("Invalid filename.")

    allowed = allowed_extensions or set(current_app.config["ALLOWED_ATTACHMENT_EXTENSIONS"])
    ok, ext = _allowed_extension(original_name, allowed)
    if not ok:
        raise ValueError(f"File extension '.{ext}' is not allowed.")

    storage_dir = get_storage_dir(category)
    stored_filename = f"{uuid.uuid4().hex}_{original_name}"
    dest_path = (storage_dir / stored_filename).resolve()

    # Prevent directory traversal
    if storage_dir.resolve() not in dest_path.parents:
        raise ValueError("Invalid storage path.")

    file_storage.save(dest_path)

    # Compute SHA-256 and file size
    sha256 = hashlib.sha256()
    with dest_path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            sha256.update(chunk)

    mime_type, _ = mimetypes.guess_type(original_name)
    return {
        "original_filename": original_name,
        "stored_filename": stored_filename,
        "storage_category": category,
        "mime_type": mime_type or file_storage.mimetype or "application/octet-stream",
        "file_size": dest_path.stat().st_size,
        "checksum_sha256": sha256.hexdigest(),
        "path": dest_path,
    }


def resolve_stored_file(category: str, stored_filename: str) -> Path:
    """Safely resolve a stored file path without allowing traversal."""
    storage_dir = get_storage_dir(category).resolve()
    safe_name = Path(stored_filename).name
    target = (storage_dir / safe_name).resolve()
    if storage_dir not in target.parents:
        raise ValueError("Access denied.")
    return target


def delete_stored_file(category: str, stored_filename: str) -> bool:
    """Delete a file from local storage if it exists."""
    try:
        target = resolve_stored_file(category, stored_filename)
        if target.exists() and target.is_file():
            target.unlink()
            return True
    except Exception as exc:
        logger.warning("Failed to delete stored file %s: %s", stored_filename, exc)
    return False


def transcribe_audio_offline(audio_path: Path, language: str = "auto") -> str | None:
    """Attempt optional offline transcription using faster-whisper or SpeechRecognition."""
    if not audio_path.exists():
        return None

    # 1. Try faster-whisper (fully offline local model)
    try:
        from faster_whisper import WhisperModel  # type: ignore

        model = WhisperModel("tiny", device="cpu", compute_type="int8")
        transcribe_options = {"task": "transcribe"}
        if language and language != "auto":
            transcribe_options["language"] = language
        segments, _ = model.transcribe(str(audio_path), **transcribe_options)
        text = " ".join(seg.text.strip() for seg in segments).strip()
        if text:
            return text
    except ImportError:
        pass
    except Exception as exc:
        logger.info("faster-whisper transcription skipped: %s", exc)

    # PocketSphinx's bundled models cannot auto-detect languages or transcribe
    # Amharic. Avoid returning misleading English guesses in either case.
    if not language or language in ("auto", "am"):
        logger.info("PocketSphinx fallback skipped: language detection/model unavailable")
        return None

    # 2. Try SpeechRecognition (PocketSphinx offline if installed)
    try:
        import speech_recognition as sr  # type: ignore

        recognizer = sr.Recognizer()
        with sr.AudioFile(str(audio_path)) as source:
            audio = recognizer.record(source)
        return recognizer.recognize_sphinx(audio)
    except Exception as exc:
        logger.info("SpeechRecognition transcription skipped: %s", exc)
        return None
