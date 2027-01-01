"""Central configuration. Values come from environment variables (.env file supported)."""
import os

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # python-dotenv is optional
    pass

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SECRET_KEY = os.getenv("SECRET_KEY", "dev-secret-change-me")
DB_PATH = os.getenv("DB_PATH", os.path.join(BASE_DIR, "kaamsetu.db"))
UPLOAD_DIR = os.getenv("UPLOAD_DIR", os.path.join(BASE_DIR, "uploads"))

# ---- LLM settings -------------------------------------------------------
# mock       -> no API calls; every agent uses its built-in scripted fallback
# anthropic  -> Anthropic Messages API
# openai     -> any OpenAI-compatible chat completions API
# gemini     -> Google Gemini generateContent API
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "gemini").lower()

ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "")

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "")

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite")

# ---- Languages ----------------------------------------------------------
LANGUAGES = {"en": "English", "hi": "हिन्दी", "mr": "मराठी"}
LANGUAGE_NAMES = {"en": "English", "hi": "Hindi", "mr": "Marathi"}
SPEECH_LANG = {"en": "en-IN", "hi": "hi-IN", "mr": "mr-IN"}  # browser / Sarvam speech language codes

# ---- Speech (STT / TTS) settings ----------------------------------------
# auto     -> pick Sarvam if SARVAM_API_KEY is set, else Bhashini if configured
# sarvam   -> force Sarvam AI
# bhashini -> force Bhashini Dhruva pipeline
# none     -> disable server speech endpoints
SPEECH_PROVIDER = os.getenv("SPEECH_PROVIDER", "auto").lower()

# ---- Auth / OTP settings ------------------------------------------------
# demo -> OTP is 123456 and shown on the verify page
# sms  -> delegate to real SMS gateway in services/auth.py
OTP_MODE = os.getenv("OTP_MODE", "demo").lower()

SARVAM_API_KEY = os.getenv("SARVAM_API_KEY", "")
SARVAM_BASE_URL = os.getenv("SARVAM_BASE_URL", "https://api.sarvam.ai")
SARVAM_STT_MODEL = os.getenv("SARVAM_STT_MODEL", "saaras:v4")
SARVAM_TTS_MODEL = os.getenv("SARVAM_TTS_MODEL", "bulbul:v3")
SARVAM_TTS_SPEAKER = os.getenv("SARVAM_TTS_SPEAKER", "shubh")

BHASHINI_USER_ID = os.getenv("BHASHINI_USER_ID", "")
BHASHINI_API_KEY = os.getenv("BHASHINI_API_KEY", "")
BHASHINI_INFERENCE_KEY = os.getenv("BHASHINI_INFERENCE_KEY", "")
BHASHINI_PIPELINE_URL = os.getenv(
    "BHASHINI_PIPELINE_URL",
    "https://dhruva-api.bhashini.gov.in/services/inference/pipeline",
)
BHASHINI_ASR_SERVICE_ID = os.getenv("BHASHINI_ASR_SERVICE_ID", "")
BHASHINI_TTS_SERVICE_ID = os.getenv("BHASHINI_TTS_SERVICE_ID", "")
