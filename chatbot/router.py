"""The endpoint that receives chat messages from the website.

No sign-in is needed, so the limits here protect our free AI quota. The answer
itself comes from chat_service.py.
"""
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from chatbot.chat_service import get_chat_response
from api.limiter import limiter

router = APIRouter()

MAX_MESSAGE_CHARS = 3000
# Known weak spots: the website sends the whole chat, so after about 15 questions it
# goes over this limit and the chat stops working. And only the number of earlier
# messages is limited, not their length.
MAX_HISTORY_ENTRIES = 30


class ChatMessage(BaseModel):
    """What the website sends: the new message, and the earlier ones of this chat.
    Over a limit, FastAPI answers with error 422 by itself."""

    message: str = Field(min_length=1, max_length=MAX_MESSAGE_CHARS)
    history: list[dict] = Field(default_factory=list, max_length=MAX_HISTORY_ENTRIES)


@router.post("/api/chat")
@limiter.limit("20/minute")
async def chat(body: ChatMessage, request: Request):
    """The chatbot's answer to one message."""
    if not body.message.strip():
        raise HTTPException(status_code=400, detail="Message cannot be empty")
    reply = await get_chat_response(body.message, body.history)
    return {"reply": reply}
