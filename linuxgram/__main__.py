"""LinuxGram - An accessible Telegram client for Linux.

Entry point for running the application with: python -m linuxgram
"""

import logging
import sys


def main() -> int:
    """Main entry point for LinuxGram."""
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Gst", "1.0")

    from gi.repository import GLib, Gst

    # Set application identifiers for notifications and desktop shells
    GLib.set_application_name("LinuxGram")
    GLib.set_prgname("linuxgram")

    # Initialize GStreamer
    Gst.init(None)

    # Set up asyncio-GLib integration
    from linuxgram.utils.async_bridge import setup_async_glib

    setup_async_glib()

    # Configure private rotating diagnostics before importing application modules.
    from linuxgram.utils.diagnostics import setup_logging

    setup_logging()

    # Import and run the application
    from linuxgram.app import LinuxGramApplication

    app = LinuxGramApplication()
    logger = logging.getLogger("linuxgram")
    try:
        exit_code = app.run(sys.argv)
    except KeyboardInterrupt:
        from linuxgram.utils.diagnostics import finish_logging

        finish_logging("keyboard_interrupt", exit_code=130)
        return 130
    except BaseException:
        from linuxgram.utils.diagnostics import finish_logging

        logger.exception("LinuxGram terminated by an unhandled exception")
        finish_logging("unhandled_exception")
        raise
    else:
        from linuxgram.utils.diagnostics import finish_logging

        finish_logging("normal_exit", exit_code=exit_code)
        return exit_code


if __name__ == "__main__":
    sys.exit(main())
