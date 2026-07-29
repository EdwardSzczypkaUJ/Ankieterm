from __future__ import annotations

import io
from pathlib import Path
from typing import Any, BinaryIO

from core.telemetry import emit, operation
from core.http_header_safety import first_issue_detail

from .ai import AIConfiguration, AIServiceError


class SpeechService:
    """Speech-to-text adapter used by natural-language filters and chart prompts."""

    def __init__(self, *, config: AIConfiguration | None = None, env: dict[str, str] | None = None) -> None:
        self.config = config or AIConfiguration.from_environment(env)
        self.model = self.config.transcription_model

    @property
    def available(self) -> bool:
        return bool(self.config.api_key) and not bool(self.config.transport_issues)

    def _client(self):
        if self.config.transport_issues:
            raise AIServiceError(
                "Nie można utworzyć bezpiecznego żądania transkrypcji: "
                + first_issue_detail(self.config.transport_issues)
            )
        try:
            from openai import OpenAI
        except ImportError as exc:  # pragma: no cover
            raise AIServiceError("Brak pakietu openai potrzebnego do transkrypcji.") from exc
        kwargs: dict[str, Any] = {
            "api_key": self.config.api_key,
            "organization": self.config.organization or "",
            "project": self.config.project or "",
        }
        if self.config.base_url:
            kwargs["base_url"] = self.config.base_url
        try:
            return OpenAI(**kwargs)
        except TypeError:
            kwargs.pop("organization", None)
            kwargs.pop("project", None)
            return OpenAI(**kwargs)

    @staticmethod
    def _as_file(audio: bytes | bytearray | str | Path | BinaryIO) -> tuple[BinaryIO, bool]:
        if isinstance(audio, (str, Path)):
            return open(audio, "rb"), True
        if isinstance(audio, (bytes, bytearray)):
            stream = io.BytesIO(bytes(audio))
            stream.name = "recording.wav"  # type: ignore[attr-defined]
            return stream, True
        if hasattr(audio, "read"):
            if not getattr(audio, "name", None):
                try:
                    audio.name = "recording.wav"  # type: ignore[attr-defined]
                except Exception:
                    pass
            return audio, False
        raise TypeError("Nieobsługiwany format nagrania.")

    @staticmethod
    def _audio_size(audio: bytes | bytearray | str | Path | BinaryIO) -> int | None:
        if isinstance(audio, (bytes, bytearray)):
            return len(audio)
        if isinstance(audio, (str, Path)):
            try:
                return int(Path(audio).stat().st_size)
            except OSError:
                return None
        try:
            position = audio.tell()
            audio.seek(0, io.SEEK_END)
            size = int(audio.tell())
            audio.seek(position)
            return size
        except Exception:
            return None

    def transcribe(self, audio: bytes | bytearray | str | Path | BinaryIO, *, language: str = "pl") -> str:
        if not self.available:
            emit(
                "speech.transcription.unavailable",
                message="Speech transcription is not configured.",
                level="WARNING",
                source="survey_studio.speech",
                object_type="speech_transcription",
                object_id=language or "auto",
                tag="speech-unavailable",
                payload={"model": self.model, "language": language},
            )
            raise AIServiceError("Transkrypcja wymaga skonfigurowanego klucza OpenAI API.")
        handle: BinaryIO | None = None
        close_after = False
        with operation(
            "speech.transcription",
            object_type="speech_transcription",
            object_id=language or "auto",
            source="survey_studio.speech",
            started_message="Speech transcription started.",
            success_message="Speech transcription completed.",
            failure_message="Speech transcription failed",
            tag="speech",
            metadata={
                "provider": self.config.provider,
                "model": self.model,
                "language": language,
                "audio_bytes": self._audio_size(audio),
            },
        ) as span:
            handle, close_after = self._as_file(audio)
            try:
                result = self._client().audio.transcriptions.create(
                    model=self.model,
                    file=handle,
                    language=language,
                )
                text = getattr(result, "text", None)
                if text is None and isinstance(result, dict):
                    text = result.get("text")
                transcript = str(text or "").strip()
                span.add(transcript_length=len(transcript))
                return transcript
            except Exception as exc:
                raise AIServiceError(f"Nie udało się przepisać nagrania: {exc}") from exc
            finally:
                if close_after and handle is not None:
                    handle.close()
