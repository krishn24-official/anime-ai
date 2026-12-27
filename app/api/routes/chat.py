from fastapi import APIRouter, Depends

from app.schemas.chat_schema import ChatRequest

from app.api.rate_limit import limit_by_ip
from app.services.chat_service import process_chat_message
from app.services.rate_limit_service import CHAT_PER_IP

router = APIRouter(prefix="/chat", tags=["Chat"])


@router.post("", dependencies=[Depends(limit_by_ip(CHAT_PER_IP))])
async def chat(payload: ChatRequest):

    return await process_chat_message(
        payload.message, payload.image_base64, payload.image_media_type
    )
