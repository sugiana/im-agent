import sys
import os
import json
from logging import getLogger
from pyramid.paster import (
    get_appsettings,
    setup_logging,
    )
from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    ContextTypes,
    CommandHandler,
    MessageHandler,
    filters,
    )
from telegramify_markdown import markdownify
from common_reply import send


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_message.chat_id
    await update.message.reply_text(f'Chat ID {chat_id}')


async def handle_message(
        update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    log = getLogger()
    msg = update.effective_message
    d = dict(date=str(msg.date), chat_id=msg.chat_id, text=msg.text)
    log.info(f'Terima {d}')
    answer = send(cf, str(msg.chat_id), msg.text, channel='telegram')
    answer = markdownify(answer)
    d = dict(chat_id=msg.chat_id, text=answer)
    log.info(f'Kirim {d}')
    await update.message.reply_text(answer, parse_mode=ParseMode.MARKDOWN_V2)


async def error_handler(
        update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    getLogger().error(
        'Exception while handling an update:', exc_info=context.error)


conf_file = sys.argv[1]
setup_logging(conf_file)
cf = get_appsettings(conf_file)

app = Application.builder().token(cf['channel.telegram_token']).build()
app.add_handler(CommandHandler('start', start))
app.add_handler(
    MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
app.add_error_handler(error_handler)
app.run_polling(allowed_updates=Update.ALL_TYPES)
