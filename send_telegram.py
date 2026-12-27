import sys
import requests
from pyramid.paster import (
    get_appsettings,
    setup_logging,
    )


conf_file = sys.argv[1]
chat_id = sys.argv[2]
message = sys.argv[3]

setup_logging(conf_file)
cf = get_appsettings(conf_file)
token = cf['channel.telegram_token']

p = dict(chat_id=chat_id, text=message)
url = f'https://api.telegram.org/bot{token}/sendMessage'
r = requests.get(url, params=p)
r = r.json()
print(r)
