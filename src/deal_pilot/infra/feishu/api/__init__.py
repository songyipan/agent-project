"""飞书 API；仅导出类，导入时不创建客户端或发起请求。"""

from deal_pilot.infra.feishu.api.card import Card, CardAPI
from deal_pilot.infra.feishu.api.docx import DocxAPI
from deal_pilot.infra.feishu.api.image import ImageAPI
from deal_pilot.infra.feishu.api.message import MessageAPI
from deal_pilot.infra.feishu.api.user import UserAPI
from deal_pilot.infra.feishu.api.wiki import WikiAPI

__all__ = ["WikiAPI", "DocxAPI", "ImageAPI", "MessageAPI", "CardAPI", "Card", "UserAPI"]
