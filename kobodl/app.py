import os
import platform
import subprocess
import threading
import webbrowser
from typing import Dict, List, Optional

from flask import (
    Flask,
    Response,
    abort,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
)

from kobodl import actions
from kobodl.downloader import DownloadManager
from kobodl.globals import Globals
from kobodl.kobo import Book, Kobo
from kobodl.settings import Settings, User

app = Flask(__name__)

# check_url -> User started in InitiateLogin; the same DeviceId must finish activation.
_pending_users: Dict[str, User] = {}
_cache_lock = threading.RLock()
_books_cache: Dict[str, List[Book]] = {}
_metadata_cache: Dict[str, Dict[str, dict]] = {}
_init_settings_cache: Dict[str, dict] = {}
_download_manager: Optional[DownloadManager] = None


def get_download_manager() -> DownloadManager:
    global _download_manager
    if _download_manager is None:
        concurrency = 2
        if Globals.Settings is not None:
            concurrency = Globals.Settings.Preferences.concurrency
        _download_manager = DownloadManager(max_workers=concurrency)
    return _download_manager


def ensure_settings_loaded() -> Settings:
    if Globals.Settings is None:
        Globals.Settings = Settings()
        Globals.Debug = Globals.Settings.Preferences.debug
    return Globals.Settings


def _open_in_file_manager(path: str) -> None:
    norm_path = os.path.normpath(os.path.abspath(path))
    if platform.system() == "Windows":
        if os.path.isfile(norm_path):
            subprocess.Popen(f'explorer.exe /select,"{norm_path}"')
        elif os.path.isdir(norm_path):
            try:
                os.startfile(norm_path)  # type: ignore[attr-defined]
            except OSError:
                subprocess.Popen(["explorer.exe", norm_path])
        else:
            parent = os.path.dirname(norm_path)
            if os.path.isdir(parent):
                os.startfile(parent)  # type: ignore[attr-defined]
    elif platform.system() == "Darwin":
        if os.path.isfile(norm_path):
            subprocess.Popen(["open", "-R", norm_path])
        else:
            subprocess.Popen(["open", norm_path])
    else:
        target = norm_path if os.path.isdir(norm_path) else os.path.dirname(norm_path)
        subprocess.Popen(["xdg-open", target])


# ---------------------------------------------------------------------------
# Modern Desktop / Web GUI entry point
# ---------------------------------------------------------------------------


@app.route('/')
def index():
    ensure_settings_loaded()
    return render_template('gui.html')


# ---------------------------------------------------------------------------
# JSON API for the Desktop GUI
# ---------------------------------------------------------------------------


@app.route('/api/users', methods=['GET'])
def api_list_users():
    settings = ensure_settings_loaded()
    return jsonify(
        {
            'users': [
                {
                    'email': u.Email,
                    'display_name': u.DisplayName,
                    'user_key': u.UserKey,
                    'device_id': u.DeviceId,
                    'logged_in': u.IsLoggedIn(),
                }
                for u in settings.UserList.users
            ]
        }
    )


@app.route('/api/users/initiate', methods=['POST'])
def api_initiate_user():
    ensure_settings_loaded()
    data = request.get_json(silent=True) or {}
    email = (data.get('email') or '').strip()
    user = User(Email=email)
    try:
        activation_url, activation_code = actions.InitiateLogin(user)
        _pending_users[activation_url] = user
        return jsonify(
            {
                'activation_url': 'https://www.kobo.com/activate',
                'activation_code': activation_code,
                'check_url': activation_url,
                'email': email,
            }
        )
    except Exception as err:
        return jsonify({'error': str(err)}), 400


@app.route('/api/users/check-activation', methods=['POST'])
def api_check_activation():
    settings = ensure_settings_loaded()
    data = request.get_json(silent=True) or {}
    check_url = data.get('check_url')
    if not check_url:
        return jsonify({'error': 'Missing check_url'}), 400

    user = _pending_users.get(check_url)
    if not user:
        return jsonify({'error': 'Login session expired, please start again'}), 400
    try:
        if actions.CheckActivation(user, check_url):
            settings.UserList.users.append(user)
            _pending_users.pop(check_url, None)
            settings.Save()
            return jsonify(
                {
                    'success': True,
                    'user': {
                        'email': user.Email,
                        'display_name': user.DisplayName,
                        'user_key': user.UserKey,
                        'device_id': user.DeviceId,
                        'logged_in': user.IsLoggedIn(),
                    },
                }
            )
        return jsonify({'success': False})
    except Exception as err:
        return jsonify({'error': str(err)}), 400


@app.route('/api/users/<user_key>', methods=['DELETE'])
def api_remove_user(user_key: str):
    settings = ensure_settings_loaded()
    removed = settings.UserList.removeUser(user_key)
    if not removed:
        return jsonify({'error': 'Account not found'}), 404
    settings.Save()
    with _cache_lock:
        _books_cache.pop(removed.UserKey, None)
        _metadata_cache.pop(removed.UserKey, None)
        _init_settings_cache.pop(removed.UserKey, None)
    get_download_manager().clear_cached_book_list(removed.UserKey)
    return jsonify({'success': True})


@app.route('/api/books', methods=['GET'])
def api_list_books():
    settings = ensure_settings_loaded()
    refresh = request.args.get('refresh', '0') == '1'
    user_filter = request.args.get('user', '').strip()
    include_read_arg = request.args.get('include_read')
    include_read = (
        settings.Preferences.include_read
        if include_read_arg is None
        else include_read_arg in ('1', 'true', 'True')
    )

    users = settings.UserList.users
    if user_filter:
        found = settings.UserList.getUser(user_filter)
        users = [found] if found else []

    dm = get_download_manager()
    job_map = dm.get_job_status_by_product()
    output_dir = settings.Preferences.output_dir
    format_str = settings.Preferences.format_str

    all_books = []
    errors = []

    for u in users:
        cache_key = f"{u.UserKey}:{'all' if include_read else 'unread'}"
        books_for_user: Optional[List[Book]] = None
        meta_for_user: Dict[str, dict] = {}
        with _cache_lock:
            if not refresh and cache_key in _books_cache:
                books_for_user = _books_cache[cache_key]
                meta_for_user = _metadata_cache.get(u.UserKey, {})

        if books_for_user is None:
            try:
                books_for_user, raw_list, meta_for_user = actions.FetchUserLibrary(
                    u, listAll=include_read
                )
                with _cache_lock:
                    _books_cache[cache_key] = books_for_user
                    _metadata_cache[u.UserKey] = meta_for_user
                dm.set_cached_book_list(u.UserKey, raw_list)
            except Exception as err:
                errors.append(f"{u.DisplayName}: {err}")
                continue

        for b in books_for_user:
            meta = meta_for_user.get(b.RevisionId)
            output_path = None
            downloaded = False
            if meta:
                try:
                    output_path = actions.MakeOutputPathForBook(
                        meta, b.Audiobook, output_dir, format_str
                    )
                    downloaded = actions.IsBookDownloaded(output_path, b.Audiobook)
                except Exception:
                    output_path = None
            job = job_map.get(f"{u.UserKey}:{b.RevisionId}")
            all_books.append(
                {
                    'revision_id': b.RevisionId,
                    'title': b.Title,
                    'author': b.Author,
                    'archived': b.Archived,
                    'audiobook': b.Audiobook,
                    'owner_key': u.UserKey,
                    'owner_display': u.DisplayName,
                    'date_added': b.DateAdded or '',
                    'cover_image_id': b.CoverImageId or '',
                    'downloaded': downloaded,
                    'output_path': output_path,
                    'job': job,
                }
            )

    return jsonify({'books': all_books, 'errors': errors})


@app.route('/api/covers/<user_key>/<image_id>', methods=['GET'])
def api_book_cover(user_key: str, image_id: str):
    settings = ensure_settings_loaded()
    safe_id = "".join(c for c in image_id if c.isalnum() or c in ('-', '_'))
    if not safe_id:
        abort(404)
    cache_dir = settings.GetCoverCacheDir()
    cache_path = os.path.join(cache_dir, f"{safe_id}.jpg")
    if os.path.isfile(cache_path):
        return send_from_directory(cache_dir, f"{safe_id}.jpg", mimetype='image/jpeg')

    user = settings.UserList.getUser(user_key)
    if not user:
        abort(404)

    kobo = Kobo(user)
    with _cache_lock:
        init_settings = _init_settings_cache.get(user.UserKey)
    if init_settings:
        kobo.InitializationSettings = init_settings
    else:
        try:
            kobo.LoadInitializationSettings()
            with _cache_lock:
                _init_settings_cache[user.UserKey] = kobo.InitializationSettings
        except Exception:
            abort(404)

    cover_bytes = kobo.DownloadCoverByImageId(safe_id, width=300, height=300)
    if not cover_bytes:
        abort(404)

    try:
        with open(cache_path, 'wb') as f:
            f.write(cover_bytes)
    except OSError:
        pass
    return Response(cover_bytes, mimetype='image/jpeg')


@app.route('/api/downloads', methods=['GET'])
def api_list_downloads():
    ensure_settings_loaded()
    return jsonify({'jobs': get_download_manager().list_jobs()})


@app.route('/api/downloads', methods=['POST'])
def api_enqueue_downloads():
    settings = ensure_settings_loaded()
    data = request.get_json(silent=True) or {}
    items = data.get('items')
    if not isinstance(items, list) or len(items) == 0:
        return jsonify({'error': 'No items provided'}), 400

    dm = get_download_manager()
    enqueued = []
    errors = []
    for item in items:
        user_key = item.get('user_key') or item.get('owner_key')
        product_id = item.get('product_id') or item.get('revision_id')
        if not user_key or not product_id:
            errors.append('Missing user_key or product_id')
            continue
        user = settings.UserList.getUser(user_key)
        if not user:
            errors.append(f'User {user_key} not found')
            continue
        job = dm.enqueue(
            user=user,
            product_id=product_id,
            title=item.get('title', product_id),
            author=item.get('author', ''),
            audiobook=bool(item.get('audiobook', False)),
        )
        enqueued.append(job.to_dict())

    return jsonify({'jobs': enqueued, 'errors': errors})


@app.route('/api/downloads/<job_id>/cancel', methods=['POST'])
def api_cancel_download(job_id: str):
    ensure_settings_loaded()
    ok = get_download_manager().cancel(job_id)
    if not ok:
        return jsonify({'error': 'Job not found'}), 404
    return jsonify({'success': True})


@app.route('/api/downloads/<job_id>/retry', methods=['POST'])
def api_retry_download(job_id: str):
    ensure_settings_loaded()
    job = get_download_manager().retry(job_id)
    if not job:
        return jsonify({'error': 'Job cannot be retried'}), 400
    return jsonify({'job': job.to_dict()})


@app.route('/api/downloads/clear', methods=['POST'])
def api_clear_downloads():
    ensure_settings_loaded()
    removed = get_download_manager().clear_finished()
    return jsonify({'removed': removed})


@app.route('/api/settings', methods=['GET'])
def api_get_settings():
    settings = ensure_settings_loaded()
    prefs = settings.Preferences
    sample_meta = {
        'Title': 'The Great Adventure',
        'RevisionId': 'a1b2c3d4-0000-0000-0000-000000000000',
        'ContributorRoles': [{'Name': 'Jane Doe', 'Role': 'Author'}],
    }
    try:
        preview_ebook = actions.MakeOutputPathForBook(
            sample_meta, False, prefs.output_dir, prefs.format_str
        )
        preview_audio = actions.MakeOutputPathForBook(
            sample_meta, True, prefs.output_dir, prefs.format_str
        )
    except Exception:
        preview_ebook = ''
        preview_audio = ''

    return jsonify(
        {
            'preferences': prefs.to_dict(),
            'config_dir': settings.ConfigDir,
            'log_path': settings.GetLogFilePath(),
            'preview_ebook': preview_ebook,
            'preview_audiobook': preview_audio,
        }
    )


@app.route('/api/settings', methods=['PUT'])
def api_update_settings():
    settings = ensure_settings_loaded()
    data = request.get_json(silent=True) or {}
    prefs = settings.Preferences

    if 'output_dir' in data and isinstance(data['output_dir'], str) and data['output_dir'].strip():
        prefs.output_dir = data['output_dir'].strip()
    if 'format_str' in data and isinstance(data['format_str'], str) and data['format_str'].strip():
        test_meta = {
            'Title': 'Sample',
            'RevisionId': 'a1b2c3d4-0000-0000-0000-000000000000',
            'ContributorRoles': [{'Name': 'Author', 'Role': 'Author'}],
        }
        try:
            actions.MakeOutputPathForBook(test_meta, False, prefs.output_dir, data['format_str'])
        except Exception as err:
            return jsonify({'error': f'Invalid format string: {err}'}), 400
        prefs.format_str = data['format_str'].strip()
    if 'include_read' in data:
        prefs.include_read = bool(data['include_read'])
    if 'include_previews' in data:
        prefs.include_previews = bool(data['include_previews'])
    if 'tag_audiobooks' in data:
        prefs.tag_audiobooks = bool(data['tag_audiobooks'])
    if 'download_covers' in data:
        prefs.download_covers = bool(data['download_covers'])
    if 'concurrency' in data:
        try:
            prefs.concurrency = max(1, min(int(data['concurrency']), 4))
        except (TypeError, ValueError):
            pass
    if 'debug' in data:
        prefs.debug = bool(data['debug'])
        Globals.Debug = prefs.debug

    settings.SavePreferences()
    return api_get_settings()


@app.route('/api/open-path', methods=['POST'])
def api_open_path():
    settings = ensure_settings_loaded()
    data = request.get_json(silent=True) or {}
    path = (data.get('path') or '').strip()
    create_if_missing = bool(data.get('create_if_missing', False))
    if not path:
        return jsonify({'error': 'No path provided'}), 400
    norm_path = os.path.normpath(os.path.abspath(path))
    is_output_or_config = norm_path in (
        os.path.normpath(os.path.abspath(settings.Preferences.output_dir)),
        os.path.normpath(os.path.abspath(settings.ConfigDir)),
    )
    if not os.path.exists(norm_path):
        if create_if_missing or is_output_or_config:
            os.makedirs(norm_path, exist_ok=True)
        else:
            parent = os.path.dirname(norm_path)
            if os.path.isdir(parent):
                norm_path = parent
            else:
                return jsonify({'error': f'Path does not exist: {norm_path}'}), 404
    try:
        _open_in_file_manager(norm_path)
        return jsonify({'success': True, 'path': norm_path})
    except Exception as err:
        return jsonify({'error': str(err)}), 500


@app.route('/api/open-url', methods=['POST'])
def api_open_url():
    data = request.get_json(silent=True) or {}
    url = (data.get('url') or '').strip()
    if not url.startswith(('https://', 'http://')):
        return jsonify({'error': 'Invalid URL'}), 400
    webbrowser.open(url)
    return jsonify({'success': True})


# ---------------------------------------------------------------------------
# Legacy Web UI routes (preserved for backwards compatibility & smoke tests)
# ---------------------------------------------------------------------------


@app.route('/user', methods=['GET', 'POST'])
def users():
    settings = ensure_settings_loaded()
    error = None
    if request.method == 'POST':
        email = request.form.get('email')
        if email:
            user = User(Email=email)
            try:
                activation_url, activation_code = actions.InitiateLogin(user)
                _pending_users[activation_url] = user
                return jsonify(
                    {
                        'activation_url': 'https://www.kobo.com/activate',
                        'activation_code': activation_code,
                        'check_url': activation_url,
                        'email': email,
                    }
                )
            except Exception as err:
                error = str(err)
        else:
            error = 'email is required'
    users_list = settings.UserList.users
    return render_template('users.j2', users=users_list, error=error)


@app.route('/user/check-activation', methods=['POST'])
def check_activation():
    settings = ensure_settings_loaded()
    data = request.get_json()
    check_url = data.get('check_url')
    email = data.get('email')

    if not check_url or not email:
        return jsonify({'error': 'Missing required parameters'}), 400

    user = _pending_users.get(check_url)
    if not user:
        # A fresh User would get a new DeviceId and reintroduce #172.
        return jsonify({'error': 'Login session expired, please start again'}), 400
    try:
        if actions.CheckActivation(user, check_url):
            settings.UserList.users.append(user)
            _pending_users.pop(check_url, None)
            settings.Save()
            return jsonify({'success': True})
        return jsonify({'success': False})
    except Exception as err:
        return jsonify({'error': str(err)}), 400


@app.route('/user/<userid>/remove', methods=['POST'])
def deleteUser(userid):
    settings = ensure_settings_loaded()
    user = settings.UserList.getUser(userid)
    if not user:
        abort(404)
    settings.UserList.users.remove(user)
    settings.Save()
    return redirect('/user')


@app.route('/user/<userid>/book', methods=['GET'])
def getUserBooks(userid, error=None, success=None):
    settings = ensure_settings_loaded()
    user = settings.UserList.getUser(userid)
    if not user:
        abort(404)
    books_iter = actions.ListBooks([user], False, None)
    return render_template(
        'books.j2',
        books=books_iter,
        error=error,
        success=success,
    )


@app.route('/user/<userid>/book/<productid>', methods=['GET'])
def downloadBook(userid, productid):
    settings = ensure_settings_loaded()
    user = settings.UserList.getUser(userid)
    if not user:
        abort(404)
    outputDir = app.config.get('output_dir') or settings.Preferences.output_dir
    os.makedirs(outputDir, exist_ok=True)
    # GetBookOrBooks always returns an absolute path
    outputFileName = actions.GetBookOrBooks(user, outputDir, productId=productid)
    if os.path.isdir(outputFileName):
        return jsonify({'status': 'downloaded', 'path': outputFileName})
    absOutputDir, tail = os.path.split(outputFileName)
    # send_from_directory must be given an absolute path to avoid confusion
    # (relative paths are relative to root_path, not working dir)
    return send_from_directory(absOutputDir, tail, as_attachment=True, download_name=tail)


@app.route('/book', methods=['GET'])
def books():
    settings = ensure_settings_loaded()
    userlist = settings.UserList.users
    books_iter = actions.ListBooks(userlist, False, None)
    return render_template('books.j2', books=books_iter)
