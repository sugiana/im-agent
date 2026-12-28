# pip install requests
from logging import getLogger
import requests
from ai_tools import run_tool


def create_headers(api_key: str):
    headers = {}
    if api_key:
        headers['Authorization'] = f'Bearer {api_key}'
    return headers


def send(
        base_url: str, model: str, messages: list, tools=None, api_key=None,
        tool_context=None):
    conv = list(messages)
    url = base_url + '/chat/completions'
    headers = create_headers(api_key)
    for _ in range(5):
        data = dict(model=model, messages=conv)
        if tools:
            data['tools'] = tools
        getLogger().debug(f'{url} {data}')
        with requests.post(url, headers=headers, json=data) as r:
            if r.status_code != 200:
                raise Exception(f'HTTP error {r.status_code}: {r.text}')
            d = r.json()
            msg = d['choices'][0]['message']
            tool_calls = msg.get('tool_calls') or []
            if not tool_calls:
                return msg.get('content')
            conv.append(dict(
                role='assistant', content=msg.get('content'),
                tool_calls=tool_calls))
            for tc in tool_calls:
                fn = tc.get('function') or {}
                result = run_tool(
                    fn.get('name', ''),
                    fn.get('arguments', ''),
                    context=tool_context,
                )
                conv.append(dict(
                    role='tool', tool_call_id=tc['id'], content=result))
