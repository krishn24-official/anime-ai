from fastapi import APIRouter, Depends

from app.schemas.chat_schema import ChatRequest

from app.api.chat_input import chat_user, check_image, check_message
from app.api.rate_limit import limit_by_ip
from app.services.chat_service import process_chat_message
from app.services.rate_limit_service import CHAT_PER_IP

router = APIRouter(prefix="/chat", tags=["Chat"])


@router.post("", dependencies=[Depends(limit_by_ip(CHAT_PER_IP))])
async def chat(payload: ChatRequest, current_user: dict = Depends(chat_user)):
    check_message(payload.message)
    image_media_type = payload.image_media_type
    if payload.image_base64:
        image_media_type = check_image(payload.image_base64, image_media_type)

    return await process_chat_message(
        payload.message, payload.image_base64, image_media_type
    )
