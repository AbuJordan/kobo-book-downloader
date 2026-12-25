import ctypes
import os
import platform
import sys
import threading
import webbrowser
from typing import Optional

from werkzeug.serving import make_server

from kobodl.app import app, ensure_settings_loaded, get_download_manager


class DesktopBridge:
    """Exposed to JavaScript as window.pywebview.api."""

    def __init__(self) -> None:
        self._window = None

    def attach_window(self, window) -> None:
        self._window = window

    def pick_folder(self, initial_dir: Optional[str] = None) -> Optional[str]:
        if self._window is None:
            return None
        import webview

        dialog_type = getattr(getattr(webview, "FileDialog", None), "FOLDER", None)
        if dialog_type is None:
            dialog_type = getattr(webview, "FOLDER_DIALOG", 20)

        directory = initial_dir if (initial_dir and os.path.isdir(initial_dir)) else ""
        result = self._window.create_file_dialog(dialog_type, directory=directory)
        if result and len(result) > 0:
            return result[0]
        return None


def _show_error_dialog(title: str, message: str) -> None:
    if platform.system() == "Windows":
        try:
            ctypes.windll.user32.MessageBoxW(0, message, title, 0x10)
            return
        except Exception:
            pass
    print(f"{title}: {message}", file=sys.stderr)


def launch_gui() -> None:
    ensure_settings_loaded()

    server = make_server("127.0.0.1", 0, app, threaded=True)
    port = server.server_port
    url = f"http://127.0.0.1:{port}/"

    server_thread = threading.Thread(target=server.serve_forever, daemon=True, name="kobodl-http")
    server_thread.start()

    try:
        import webview

        bridge = DesktopBridge()
        window = webview.create_window(
            "Kobo Book & Audiobook Downloader",
            url=url,
            js_api=bridge,
            width=1120,
            height=760,
            min_size=(860, 560),
        )
        bridge.attach_window(window)
        webview.start()
    except Exception as err:
        _show_error_dialog(
            "Kobo Downloader — Desktop Window Unavailable",
            (
                f"Could not open the embedded desktop window ({err}).\n\n"
                "If you are on Windows 10, make sure Microsoft Edge WebView2 Runtime is installed.\n"
                f"Opening the interface in your web browser instead: {url}"
            ),
        )
        webbrowser.open(url)
        try:
            server_thread.join()
        except KeyboardInterrupt:
            pass
    finally:
        try:
            get_download_manager().shutdown()
        except Exception:
            pass
        try:
            server.shutdown()
        except Exception:
            pass


if __name__ == "__main__":
    launch_gui()
