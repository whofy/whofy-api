# Groq: models and limits

Checked on 28 Dec 2026 from Groq's own replies to our key. Groq changes these, so check again before relying on them.

## Which model does what

| Job | Model | Set in |
|---|---|---|
| Reading resumes | `openai/gpt-oss-120b` | `PARSE_MODEL` in `resume/resume_parser.py` |
| Chatbot | `qwen/qwen3.8-27b` (Groq calls it a preview model) | `CHAT_MODEL` in `chatbot/chat_service.py` |

## Free plan limits, for each model

| Requests per minute | Requests per day | Tokens per minute | Tokens per day |
|---|---|---|---|
| 10 | 100 | 8,000 | 200,000 |

- Each model has its own limits. That is why resumes and the chatbot use different models.
- The two API keys belong to one Groq account, so a second key does not give more requests.
- The old site (MongoDB version) uses the same account and shares these limits.
- When a limit is reached, visitors see "temporarily unavailable" (error 429) until Groq allows requests again. There is no backup yet.

## Our own limits, for each visitor

| Action | Limit |
|---|---|
| Resume upload | 5 per minute |
| Chat message | 20 per minute |

## Keys

Put `GROQ_RESUME_PARSER_API_KEY` and `GROQ_CHATBOT_API_KEY` in `.env` on the laptop, and in Render for the live API.
