from pydantic import Field

from deal_pilot.core.config.base_settings import BaseSettingsWithEnv


class GraphDBSettings(BaseSettingsWithEnv):
    url: str = "http://127.0.0.1:7200"
    repository: str = "deal-pilot"
    username: str = ""
    password: str = ""
    timeout: float = Field(default=30.0, gt=0)

    model_config = {"env_prefix": "GRAPHDB_"}


graphdb_settings = GraphDBSettings()
