from ai_tools import TOOLS
from ai_completions import send as completions


# Riwayat percakapan
users = dict()


def send(cf: dict, user: str, message: str) -> str:
    messages = users.get(user, [])
    messages.append(dict(role='user', content=message))
    answer = completions(
        cf['openai.url'], cf['openai.model'], messages, TOOLS,
        cf['openai.api_key'])
    messages.append(dict(role='assistant', content=answer))
    users[user] = messages
    return answer
