"""Чтение и проверка config/config.yaml."""
import copy
import logging
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ValidationError, field_validator, model_validator

from app.core import paths

logger = logging.getLogger(__name__)

APP_VERSION = "0.21.0"


PITCH_LIMIT = 6.0  # допустимый тембр, полутонов в обе стороны


class ConfigError(Exception):
    """Конфигурация отсутствует или некорректна."""


class AppCfg(BaseModel):
    host: str = "127.0.0.1"
    base_port: int = 7860
    port_range: int = 30
    shutdown_grace_sec: int = 10
    startup_wait_sec: int = 120
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"


class LangCodes(BaseModel):
    asr: str
    tts: str


class UiCfg(BaseModel):
    default_language: str
    languages: dict[str, LangCodes]

    @model_validator(mode="after")
    def _default_known(self) -> "UiCfg":
        if self.default_language not in self.languages:
            raise ValueError("ui.default_language отсутствует в ui.languages")
        return self


class RuntimeCfg(BaseModel):
    python_version: str = "3.12"


class DownloadCfg(BaseModel):
    """Откуда автоматически скачать модель: архив .tar.* по https, зеркала пробуются по очереди."""
    urls: list[str] = []
    hf_repo: str = ""            # репозиторий Hugging Face с файлами модели по отдельности (пробуется первым)
    hf_hosts: list[str] = ["https://huggingface.co", "https://hf-mirror.com"]
    mirrors: list[str] = ["https://ghproxy.net/", "https://ghp.ci/"]   # префиксы для github-ссылок
    sha256: str = ""             # пусто = проверка суммы пропускается (целостность проверит архив)

    @field_validator("urls", "hf_hosts", "mirrors")
    @classmethod
    def _https(cls, v: list[str]) -> list[str]:
        for url in v:
            if not url.startswith("https://"):
                raise ValueError(f"разрешены только адреса https://, получено: {url}")
        return v

    @field_validator("sha256")
    @classmethod
    def _hex(cls, v: str) -> str:
        v = v.strip().lower()
        if v and (len(v) != 64 or any(c not in "0123456789abcdef" for c in v)):
            raise ValueError("sha256 должен быть строкой из 64 шестнадцатеричных символов")
        return v


class ModelCfg(BaseModel):
    id: str
    folder: str
    dir: str = ""
    files: dict[str, list[str]]  # ключ -> допустимые имена файла, первый найденный выигрывает
    min_size_kb: int = 1
    variant: str = ""            # информационно; фактическая версия определяется по найденным файлам
    download: DownloadCfg = DownloadCfg()

    @field_validator("files", mode="before")
    @classmethod
    def _names_as_lists(cls, v: object) -> object:
        """Имя файла можно писать строкой или списком вариантов (int8 / полная версия)."""
        if not isinstance(v, dict):
            return v
        out = {key: ([names] if isinstance(names, str) else names) for key, names in v.items()}
        if any(not names for names in out.values()):
            raise ValueError("для каждого файла нужно хотя бы одно имя")
        return out


class ModelsCfg(BaseModel):
    auto_download: bool = False  # по умолчанию загрузка только по кнопке пользователя
    asr: ModelCfg
    tts: ModelCfg


class AsrCfg(BaseModel):
    max_record_sec: int = 120
    min_record_sec: float = 0.4
    tail_silence_samples: int = 11200


class TtsCfg(BaseModel):
    voice: str = "F2"
    pitch: float = 0.0           # тембр в полутонах
    steps: int = 6
    workers: int = 2
    split_text: bool = True      # False: весь текст идёт в синтез одним куском
    chunk_sentences: list[int] = [2, 3]
    chunk_max_chars: int = 400
    single_chunk_max_chars: int = 300
    pause_ms: int = 120

    @field_validator("chunk_sentences")
    @classmethod
    def _pair(cls, v: list[int]) -> list[int]:
        if len(v) != 2 or v[0] < 1 or v[0] > v[1]:
            raise ValueError("нужны два числа: минимум и максимум, минимум не больше максимума")
        return v

    @field_validator("pitch")
    @classmethod
    def _pitch(cls, v: float) -> float:
        if not -PITCH_LIMIT <= v <= PITCH_LIMIT:
            raise ValueError(f"pitch должен быть от -{PITCH_LIMIT:g} до {PITCH_LIMIT:g} полутонов")
        return v

    @field_validator("workers")
    @classmethod
    def _workers(cls, v: int) -> int:
        if v < 1:
            raise ValueError("workers должен быть не меньше 1")
        return v


class CloudflareCfg(BaseModel):
    """Cloudflare Workers AI (временно, для разработки): OpenAI-совместимый endpoint."""

    account_id: str = ""      # Account ID из панели Cloudflare
    api_token: str = ""       # API Token (права Workers AI); если задан, ключ из настроек не нужен
    model: str = ""           # например: @cf/meta/llama-3.2-11b-vision-instruct


class PricingCfg(BaseModel):
    """Тарифы активной модели для расчёта расходов (logs/llm_usage.*). Цена за 1 млн токенов."""

    currency: str = "₽"
    input_per_m: float = 5.29        # новый (не из кэша) вход
    output_per_m: float = 13.21      # выход, размышления входят сюда
    cache_read_per_m: float = 0.93   # вход, прочитанный из кэша


class LlmCfg(BaseModel):
    provider: Literal["openrouter", "cloudflare", "selectel", "selectel_aig"] = "openrouter"
    base_url: str = ""
    model: str = ""
    extra_headers: dict[str, str] = {}
    api_key_source: Literal["file", "env", "dev_config"] = "file"
    env_var_name: str = "AITUTOR_API_KEY"
    dev_api_key: str = ""
    temperature: float = 0.4
    max_tokens_block: int = 900
    max_tokens_chat: int = 4000   # режим «Чат»: ответ свободной длины
    reasoning_enabled: bool = False         # размышления модели при ответе (по умолчанию выключены везде); в UI можно изменить
    reasoning_effort: Literal["low", "high", "max"] = "high"   # глубина размышлений, когда они включены (кнопки в UI)
    limits_enabled: bool = True             # False = max_tokens не отправляется вообще (лимит модели/провайдера)
    first_token_timeout_sec: int = 40        # нет текста ответа за это время: обрыв и повтор без размышлений
    slow_call_sec: float = 20.0              # вызов дольше этого времени помечается SLOW в llm_calls.log
    cloudflare: CloudflareCfg = CloudflareCfg()
    pricing: PricingCfg = PricingCfg()
    request_timeout_sec: int = 60
    inter_token_timeout_sec: int = 25        # пауза посреди ответа дольше этого: обрыв и продолжение с места разрыва
    max_resumes: int = 2                     # сколько раз дописывать ответ после обрыва посреди текста
    max_continuations: int = 3
    vision_enabled: bool = False
    context_max_messages: int = 12
    raw_log: bool = True                    # писать сырые ответы модели в logs/llm_raw.log
    raw_log_prompt: bool = False            # писать и промпт (в нём текст ученика), по умолчанию выключено
    raw_log_reasoning: bool = True          # писать рассуждения модели, если провайдер их присылает
    raw_log_max_mb: int = 20                # размер одного файла llm_raw.log до ротации
    raw_log_backups: int = 5                # сколько старых файлов хранить


def _llm_model(self: LlmCfg) -> str:
    return self.cloudflare.model if self.provider == "cloudflare" else self.model


def _llm_base_url(self: LlmCfg) -> str:
    if self.provider == "cloudflare":
        return f"https://api.cloudflare.com/client/v4/accounts/{self.cloudflare.account_id}/ai/v1"
    return self.base_url


LlmCfg.active_model = property(_llm_model)          # модель выбранного провайдера
LlmCfg.active_base_url = property(_llm_base_url)    # адрес API выбранного провайдера


class GenerationCfg(BaseModel):
    max_block_words: int = 200
    plan_steps: list[int] = [3, 50]
    stress_marks: bool = False   # просить модель ставить знак ударения (U+0301) в тексте для озвучки


class Config(BaseModel):
    app: AppCfg = AppCfg()
    ui: UiCfg
    runtime: RuntimeCfg = RuntimeCfg()
    models: ModelsCfg
    asr: AsrCfg = AsrCfg()
    tts: TtsCfg = TtsCfg()
    llm: LlmCfg = LlmCfg()
    generation: GenerationCfg = GenerationCfg()


def _read_yaml(path: Path) -> dict:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"Не удалось прочитать {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"Файл {path} пуст или имеет неверный формат")
    return raw


def _merge(base: dict, extra: dict) -> dict:
    """Рекурсивно накладывает extra на base (словари сливаются, остальное заменяется)."""
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value
    return base


_LOCKED_LLM_KEYS = ("provider", "base_url", "model", "extra_headers", "cloudflare")


def load_config(path: Path = paths.CONFIG_FILE) -> Config:
    if not path.is_file():
        raise ConfigError(f"Не найден файл конфигурации: {path}")
    raw = _read_yaml(path)
    # Адрес и модель ИИ-сервиса задаёт только основной config.yaml: программа работает с ключом разработчика,
    # поэтому config.local.yaml не может подменить провайдера, адрес, модель и заголовки запросов.
    llm_raw = raw.get("llm") if isinstance(raw.get("llm"), dict) else {}
    locked = {key: copy.deepcopy(llm_raw[key]) for key in _LOCKED_LLM_KEYS if key in llm_raw}
    local = path.with_name("config.local.yaml")  # личные настройки, в git не попадает, при обновлении не затирается
    if local.is_file():
        raw = _merge(raw, _read_yaml(local))
        if any(raw.get("llm", {}).get(key) != value for key, value in locked.items()):
            logger.warning("config.local.yaml: настройки ИИ-сервиса (%s) игнорируются", ", ".join(_LOCKED_LLM_KEYS))
        raw.setdefault("llm", {}).update(locked)
    try:
        return Config.model_validate(raw)
    except ValidationError as exc:
        lines = [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()]
        raise ConfigError("Ошибки в config.yaml:\n" + "\n".join(lines)) from exc


@lru_cache(maxsize=1)
def get_config() -> Config:
    return load_config()


def model_dir(kind: Literal["asr", "tts"]) -> Path:
    """Папка модели: путь разработчика из конфига или стандартная в {app}\\models."""
    model = getattr(get_config().models, kind)
    if model.dir:
        return Path(model.dir)
    return default_model_dir(kind)


def default_model_dir(kind: Literal["asr", "tts"]) -> Path:
    """Стандартная папка модели внутри проекта: сюда же идёт автозагрузка."""
    return paths.MODELS / kind / getattr(get_config().models, kind).folder
