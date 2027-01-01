"""Speech-to-text and text-to-speech helper supporting Sarvam AI and Bhashini.

Used by:
  POST /api/speech  -> transcribe(audio_bytes, filename, mime_type, lang)
  POST /api/tts     -> synthesize(text, lang)
"""
import base64
import os

import requests

import config

TIMEOUT = 60

_EXT_AUDIO_FORMAT = {
    ".wav": "wav",
    ".mp3": "mp3",
    ".ogg": "ogg",
    ".opus": "opus",
    ".flac": "flac",
    ".webm": "webm",
    ".m4a": "m4a",
}


class SpeechError(Exception):
    """Raised when an upstream speech provider returns an error."""


class SpeechNotConfiguredError(SpeechError):
    """Raised when no speech provider credentials are configured."""


def _bhashini_key() -> str:
    return config.BHASHINI_INFERENCE_KEY or config.BHASHINI_API_KEY


def available_provider() -> str:
    """Return 'sarvam', 'bhashini', or '' based on config."""
    pref = (config.SPEECH_PROVIDER or "auto").lower()
    if pref in ("none", "off", "mock", "browser"):
        return ""
    if pref == "sarvam":
        return "sarvam" if config.SARVAM_API_KEY else ""
    if pref == "bhashini":
        return "bhashini" if _bhashini_key() else ""
    # auto
    if config.SARVAM_API_KEY:
        return "sarvam"
    if _bhashini_key():
        return "bhashini"
    return ""


def _sarvam_lang_code(lang: str) -> str:
    return config.SPEECH_LANG.get(lang, "en-IN")


def _audio_format(filename: str, mime_type: str) -> str:
    ext = os.path.splitext(filename or "")[1].lower()
    if ext in _EXT_AUDIO_FORMAT:
        return _EXT_AUDIO_FORMAT[ext]
    mime = (mime_type or "").lower()
    for fmt in ("wav", "webm", "ogg", "mp3", "flac", "m4a"):
        if fmt in mime:
            return fmt
    return "wav"


def _raise_for_status(r):
    if r.status_code >= 400:
        raise SpeechError(f"Speech API error {r.status_code}: {r.text[:300]}")


# ------------------------------------------------------------------ STT
def transcribe(audio_bytes: bytes, filename: str = "audio.webm", mime_type: str = "audio/webm",
               lang: str = "mr") -> dict:
    if not audio_bytes:
        raise SpeechError("Audio clip is empty.")
    provider = available_provider()
    if not provider:
        raise SpeechNotConfiguredError(
            "No speech provider configured. Set SARVAM_API_KEY or BHASHINI_INFERENCE_KEY in .env."
        )
    if provider == "sarvam":
        return _sarvam_stt(audio_bytes, filename, mime_type, lang)
    return _bhashini_stt(audio_bytes, filename, mime_type, lang)


def _sarvam_stt(audio_bytes: bytes, filename: str, mime_type: str, lang: str) -> dict:
    url = f"{config.SARVAM_BASE_URL.rstrip('/')}/speech-to-text"
    headers = {"api-subscription-key": config.SARVAM_API_KEY}
    files = {"file": (filename or "audio.webm", audio_bytes, mime_type or "audio/webm")}
    data = {"model": config.SARVAM_STT_MODEL, "mode": "transcribe"}
    if lang in config.SPEECH_LANG:
        data["language_code"] = _sarvam_lang_code(lang)
    try:
        r = requests.post(url, headers=headers, files=files, data=data, timeout=TIMEOUT)
    except requests.RequestException as exc:
        raise SpeechError(f"Sarvam STT request failed: {exc}") from exc
    _raise_for_status(r)
    payload = r.json()
    return {
        "text": (payload.get("transcript") or "").strip(),
        "language_code": payload.get("language_code") or _sarvam_lang_code(lang),
        "provider": "sarvam",
    }


def _bhashini_stt(audio_bytes: bytes, filename: str, mime_type: str, lang: str) -> dict:
    if not config.BHASHINI_ASR_SERVICE_ID:
        raise SpeechNotConfiguredError(
            "Set BHASHINI_ASR_SERVICE_ID in .env for Bhashini speech-to-text."
        )
    audio_b64 = base64.b64encode(audio_bytes).decode("ascii")
    task_cfg = {
        "language": {"sourceLanguage": lang or "mr"},
        "serviceId": config.BHASHINI_ASR_SERVICE_ID,
        "audioFormat": _audio_format(filename, mime_type),
        "samplingRate": 16000,
    }
    payload = {
        "pipelineTasks": [{"taskType": "asr", "config": task_cfg}],
        "inputData": {"audio": [{"audioContent": audio_b64}]},
    }
    headers = {
        "Authorization": _bhashini_key(),
        "Content-Type": "application/json",
    }
    if config.BHASHINI_USER_ID:
        headers["userID"] = config.BHASHINI_USER_ID
    try:
        r = requests.post(config.BHASHINI_PIPELINE_URL, headers=headers, json=payload, timeout=TIMEOUT)
    except requests.RequestException as exc:
        raise SpeechError(f"Bhashini STT request failed: {exc}") from exc
    _raise_for_status(r)
    resp = r.json().get("pipelineResponse") or []
    text = ""
    if resp and isinstance(resp[0], dict):
        outputs = resp[0].get("output") or []
        if outputs and isinstance(outputs[0], dict):
            text = (outputs[0].get("source") or "").strip()
    return {
        "text": text,
        "language_code": _sarvam_lang_code(lang),
        "provider": "bhashini",
    }


# ------------------------------------------------------------------ TTS
def synthesize(text: str, lang: str = "mr") -> dict:
    clean = (text or "").strip()
    if not clean:
        raise SpeechError("Text is empty.")
    provider = available_provider()
    if not provider:
        raise SpeechNotConfiguredError(
            "No speech provider configured. Set SARVAM_API_KEY or BHASHINI_INFERENCE_KEY in .env."
        )
    if provider == "sarvam":
        return _sarvam_tts(clean[:2500], lang)
    return _bhashini_tts(clean[:2500], lang)


def _sarvam_tts(text: str, lang: str) -> dict:
    url = f"{config.SARVAM_BASE_URL.rstrip('/')}/text-to-speech"
    headers = {
        "api-subscription-key": config.SARVAM_API_KEY,
        "Content-Type": "application/json",
    }
    payload = {
        "text": text,
        "language_code": _sarvam_lang_code(lang),
        "model": config.SARVAM_TTS_MODEL,
        "speaker": config.SARVAM_TTS_SPEAKER,
        "output_audio_codec": "wav",
    }
    try:
        r = requests.post(url, headers=headers, json=payload, timeout=TIMEOUT)
    except requests.RequestException as exc:
        raise SpeechError(f"Sarvam TTS request failed: {exc}") from exc
    _raise_for_status(r)
    audios = r.json().get("audios") or []
    if not audios:
        raise SpeechError("Sarvam TTS returned no audio.")
    try:
        raw = base64.b64decode(audios[0])
    except Exception as exc:
        raise SpeechError(f"Invalid audio returned by Sarvam TTS: {exc}") from exc
    return {"audio": raw, "mime_type": "audio/wav", "provider": "sarvam"}


def _bhashini_tts(text: str, lang: str) -> dict:
    if not config.BHASHINI_TTS_SERVICE_ID:
        raise SpeechNotConfiguredError(
            "Set BHASHINI_TTS_SERVICE_ID in .env for Bhashini text-to-speech."
        )
    payload = {
        "pipelineTasks": [
            {
                "taskType": "tts",
                "config": {
                    "language": {"sourceLanguage": lang or "mr"},
                    "serviceId": config.BHASHINI_TTS_SERVICE_ID,
                    "gender": "female",
                    "audioFormat": "wav",
                },
            }
        ],
        "inputData": {"input": [{"source": text}]},
    }
    headers = {
        "Authorization": _bhashini_key(),
        "Content-Type": "application/json",
    }
    if config.BHASHINI_USER_ID:
        headers["userID"] = config.BHASHINI_USER_ID
    try:
        r = requests.post(config.BHASHINI_PIPELINE_URL, headers=headers, json=payload, timeout=TIMEOUT)
    except requests.RequestException as exc:
        raise SpeechError(f"Bhashini TTS request failed: {exc}") from exc
    _raise_for_status(r)
    resp = r.json().get("pipelineResponse") or []
    audio_b64 = ""
    if resp and isinstance(resp[0], dict):
        audios = resp[0].get("audio") or []
        if audios and isinstance(audios[0], dict):
            audio_b64 = audios[0].get("audioContent") or ""
    if not audio_b64:
        raise SpeechError("Bhashini TTS returned no audio.")
    try:
        raw = base64.b64decode(audio_b64)
    except Exception as exc:
        raise SpeechError(f"Invalid audio returned by Bhashini TTS: {exc}") from exc
    return {"audio": raw, "mime_type": "audio/wav", "provider": "bhashini"}
