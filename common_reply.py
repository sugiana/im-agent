from ai_tools import TOOLS
from ai_completions import send as completions


# Riwayat percakapan
users = dict()


def send(cf: dict, user: str, message: str, channel: str = 'wa') -> str:
    recipient = str(user)
    key = (channel, recipient)
    messages = users.get(key, [])
    messages.append(dict(role='user', content=message))
    tool_context = dict(cf=cf, channel=channel, recipient=recipient)
    answer = completions(
        cf['openai.url'], cf['openai.model'], messages, TOOLS,
        cf['openai.api_key'], tool_context=tool_context)
    messages.append(dict(role='assistant', content=answer))
    users[key] = messages
    return answer
