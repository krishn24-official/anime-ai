from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.chat_input import chat_user, check_message
from app.api.rate_limit import limit_by_ip
from app.services.agent_service import run_agent
from app.services.rate_limit_service import CHAT_PER_IP

router = APIRouter(prefix="/agent", tags=["Agent"])


class AgentRequest(BaseModel):
    message: str


@router.post("", dependencies=[Depends(limit_by_ip(CHAT_PER_IP))])
async def agent(payload: AgentRequest, current_user: dict = Depends(chat_user)):
    """
    Agentic AI endpoint. The agent can call multiple tools (birthdays,
    news, search, character info) to answer complex multi-step questions.

    Example questions:
    - "Which characters have birthdays today and is there any news about them?"
    - "What's the latest anime news?"
    - "Tell me everything about Naruto Uzumaki"
    - "Are there any anime anniversaries today?"
    - "What movies are in the database and what are their ratings?"
    """
    check_message(payload.message)
    return await run_agent(payload.message)
