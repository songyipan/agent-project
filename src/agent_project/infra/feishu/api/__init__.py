"""飞书 API；仅导出类，导入时不创建客户端或发起请求。"""

from agent_project.infra.feishu.api.card import Card, CardAPI
from agent_project.infra.feishu.api.docx import DocxAPI
from agent_project.infra.feishu.api.image import ImageAPI
from agent_project.infra.feishu.api.message import MessageAPI
from agent_project.infra.feishu.api.user import UserAPI
from agent_project.infra.feishu.api.wiki import WikiAPI

__all__ = ["WikiAPI", "DocxAPI", "ImageAPI", "MessageAPI", "CardAPI", "Card", "UserAPI"]
