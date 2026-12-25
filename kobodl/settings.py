import dataclasses
import json
import os
import platform
import shutil
import threading
from typing import List, Optional, Union

from dataclasses_json import dataclass_json


@dataclass_json
@dataclasses.dataclass
class User:
    Email: str = ""
    DeviceId: str = ""
    SerialNumber: str = ""
    AccessToken: str = ""
    RefreshToken: str = ""
    UserId: str = ""
    UserKey: str = ""

    @property
    def DisplayName(self) -> str:
        """Email if known, else a short UserKey (Kobo may not return an email)."""
        return self.Email or self.UserKey[:8]

    def AreAuthenticationSettingsSet(self) -> bool:
        return len(self.DeviceId) > 0 and len(self.AccessToken) > 0 and len(self.RefreshToken) > 0

    def IsLoggedIn(self) -> bool:
        return len(self.UserId) > 0 and len(self.UserKey) > 0


@dataclass_json
@dataclasses.dataclass
class UserList:
    users: List[User] = dataclasses.field(default_factory=list)

    def getUser(self, identifier: str) -> Union[User, None]:
        for user in self.users:
            if (
                user.Email == identifier
                or user.UserKey == identifier
                or user.DeviceId == identifier
            ):
                return user
        return None

    def removeUser(self, identifier: str) -> Union[User, None]:
        """returns the removed user"""
        user = self.getUser(identifier)
        if user:
            i = self.users.index(user)
            return self.users.pop(i)
        return None


def _get_documents_dir() -> str:
    if platform.system() == "Windows":
        try:
            import ctypes

            buf = ctypes.create_unicode_buffer(260)
            # CSIDL_PERSONAL (0x0005) returns the user's real Windows Documents folder
            if ctypes.windll.shell32.SHGetFolderPathW(None, 0x0005, None, 0, buf) == 0 and buf.value:
                return buf.value
        except Exception:
            pass
    return os.path.join(os.path.expanduser("~"), "Documents")


def _default_output_dir() -> str:
    docs = _get_documents_dir()
    if os.path.isdir(docs):
        return os.path.join(docs, "Kobo Downloads")
    return os.path.join(os.path.expanduser("~"), "Kobo Downloads")


@dataclasses.dataclass
class AppPreferences:
    output_dir: str = dataclasses.field(default_factory=_default_output_dir)
    format_str: str = r"{Author} - {Title} {ShortRevisionId}"
    include_read: bool = True
    include_previews: bool = False
    tag_audiobooks: bool = True
    download_covers: bool = True
    concurrency: int = 2
    debug: bool = False

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "AppPreferences":
        valid_fields = {f.name for f in dataclasses.fields(cls)}
        filtered = {k: v for k, v in data.items() if k in valid_fields}
        prefs = cls(**filtered)
        prefs.concurrency = max(1, min(int(prefs.concurrency or 1), 4))
        if not prefs.output_dir:
            prefs.output_dir = _default_output_dir()
        if not prefs.format_str:
            prefs.format_str = r"{Author} - {Title} {ShortRevisionId}"
        return prefs


class Settings:
    def __init__(self, configpath: Optional[str] = None):
        self._lock = threading.RLock()
        self.SettingsFilePath = configpath or Settings.__GetCacheFilePath()
        self.ConfigDir = os.path.dirname(os.path.abspath(self.SettingsFilePath))
        self.PreferencesFilePath = os.path.join(self.ConfigDir, "preferences.json")
        self.UserList = self.Load()
        self.Preferences = self.LoadPreferences()

    def Load(self) -> UserList:
        with self._lock:
            if not os.path.isfile(self.SettingsFilePath):
                return UserList()
            with open(self.SettingsFilePath, "r", encoding="utf-8") as f:
                jsonText = f.read()
                if not jsonText.strip():
                    return UserList()
                return UserList.from_json(jsonText)

    def Save(self) -> None:
        with self._lock:
            os.makedirs(os.path.dirname(os.path.abspath(self.SettingsFilePath)), exist_ok=True)
            tmp_path = self.SettingsFilePath + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                f.write(self.UserList.to_json(indent=4))
            os.replace(tmp_path, self.SettingsFilePath)

    def LoadPreferences(self) -> AppPreferences:
        with self._lock:
            if not os.path.isfile(self.PreferencesFilePath):
                return AppPreferences()
            try:
                with open(self.PreferencesFilePath, "r", encoding="utf-8") as f:
                    data = json.load(f)
                return AppPreferences.from_dict(data)
            except Exception:
                return AppPreferences()

    def SavePreferences(self) -> None:
        with self._lock:
            os.makedirs(self.ConfigDir, exist_ok=True)
            tmp_path = self.PreferencesFilePath + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(self.Preferences.to_dict(), f, indent=2)
            os.replace(tmp_path, self.PreferencesFilePath)

    def GetLogFilePath(self) -> str:
        os.makedirs(self.ConfigDir, exist_ok=True)
        return os.path.join(self.ConfigDir, "debug.log")

    def GetCoverCacheDir(self) -> str:
        cache_dir = os.path.join(self.ConfigDir, "covers")
        os.makedirs(cache_dir, exist_ok=True)
        return cache_dir

    @staticmethod
    def __GetCacheFilePath() -> str:
        if platform.system() == "Windows":
            appdata = os.environ.get("APPDATA")
            if appdata and os.path.isdir(appdata):
                target_dir = os.path.join(appdata, "kobodl")
                target_file = os.path.join(target_dir, "kobodl.json")
                if not os.path.isfile(target_file):
                    # Migrate legacy config if present so existing users keep their logins.
                    home = os.path.expanduser("~")
                    for legacy in (
                        os.path.join(home, ".config", "kobodl.json"),
                        os.path.join(home, "kobodl.json"),
                    ):
                        if os.path.isfile(legacy):
                            try:
                                os.makedirs(target_dir, exist_ok=True)
                                shutil.copy2(legacy, target_file)
                            except OSError:
                                return legacy
                            break
                return target_file

        cacheHome = os.environ.get("XDG_CONFIG_HOME")
        if (cacheHome is None) or (not os.path.isdir(cacheHome)):
            home = os.path.expanduser("~")
            cacheHome = os.path.join(home, ".config")
            if not os.path.isdir(cacheHome):
                cacheHome = home

        return os.path.join(cacheHome, "kobodl.json")
