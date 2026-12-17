from agent_project.core.config.base_settings import BaseSettingsWithEnv


class OpenAISettings(BaseSettingsWithEnv):
    api_key: str = ""
    base_url: str = ""
    default_model: str = ""
    root_url: str = ""

    model_config = {"env_prefix": "OPENAI_"}


openai_settings = OpenAISettings()
