from __future__ import annotations

import atexit
from typing import Any
import weakref

from pyramid.config import Configurator

from im_agent.config import load_config
from im_agent.reader import ReaderManager
from im_agent.runner import ChannelRunner
from im_agent.views import build_rpc_methods, send_view


def _register_shutdown(manager: ReaderManager) -> None:
    ref = weakref.ref(manager)

    def _cleanup() -> None:
        obj = ref()
        if obj is not None:
            obj.stop()

    atexit.register(_cleanup)


def main(global_config: dict[str, Any], **settings: Any):
    """Pyramid WSGI application entry point."""
    app_config = load_config(settings)
    runner = ChannelRunner(app_config)
    methods = build_rpc_methods(runner)
    reader_manager = ReaderManager(app_config)

    with Configurator(settings=settings) as config:
        config.registry["im_agent.config"] = app_config
        config.registry["im_agent.runner"] = runner
        config.registry["im_agent.methods"] = methods
        config.registry["im_agent.readers"] = reader_manager

        config.add_route("send", "/send")
        config.add_view(send_view, route_name="send", request_method="POST")
        app = config.make_wsgi_app()

    reader_manager.start()
    _register_shutdown(reader_manager)
    return app
