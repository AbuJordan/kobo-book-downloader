import concurrent.futures
import dataclasses
import threading
import time
import uuid
from typing import Dict, List, Optional

from kobodl import actions
from kobodl.globals import Globals
from kobodl.kobo import DownloadCancelledException
from kobodl.settings import User


@dataclasses.dataclass
class DownloadJob:
    id: str
    user_key: str
    user_display: str
    product_id: str
    title: str
    author: str
    audiobook: bool
    status: str = "queued"  # queued | downloading | tagging | completed | failed | cancelled
    percent: float = 0.0
    message: str = "Waiting in queue..."
    part: Optional[int] = None
    total_parts: Optional[int] = None
    output_path: Optional[str] = None
    error: Optional[str] = None
    created_at: float = dataclasses.field(default_factory=time.time)
    updated_at: float = dataclasses.field(default_factory=time.time)

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)


class DownloadManager:
    def __init__(self, max_workers: int = 2):
        self._lock = threading.RLock()
        self._max_workers = max(1, min(max_workers, 4))
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=self._max_workers,
            thread_name_prefix="kobodl-worker",
        )
        # Serialize audiobook downloads to stay polite with Kobo/S3 multi-part fetches.
        self._audiobook_sem = threading.Semaphore(1)
        self._jobs: Dict[str, DownloadJob] = {}
        self._job_order: List[str] = []
        self._cancel_events: Dict[str, threading.Event] = {}
        self._cached_book_lists: Dict[str, list] = {}

    def set_cached_book_list(self, user_key: str, raw_book_list: list) -> None:
        with self._lock:
            self._cached_book_lists[user_key] = raw_book_list

    def get_cached_book_list(self, user_key: str) -> Optional[list]:
        with self._lock:
            return self._cached_book_lists.get(user_key)

    def clear_cached_book_list(self, user_key: Optional[str] = None) -> None:
        with self._lock:
            if user_key is None:
                self._cached_book_lists.clear()
            else:
                self._cached_book_lists.pop(user_key, None)

    def _find_active_job(self, user_key: str, product_id: str) -> Optional[DownloadJob]:
        for jid in self._job_order:
            job = self._jobs[jid]
            if (
                job.user_key == user_key
                and job.product_id == product_id
                and job.status in ("queued", "downloading", "tagging")
            ):
                return job
        return None

    def enqueue(
        self,
        user: User,
        product_id: str,
        title: str,
        author: str,
        audiobook: bool,
    ) -> DownloadJob:
        with self._lock:
            existing = self._find_active_job(user.UserKey, product_id)
            if existing is not None:
                return existing

            job_id = uuid.uuid4().hex[:12]
            job = DownloadJob(
                id=job_id,
                user_key=user.UserKey,
                user_display=user.DisplayName,
                product_id=product_id,
                title=title or product_id,
                author=author or "",
                audiobook=bool(audiobook),
            )
            cancel_event = threading.Event()
            self._jobs[job_id] = job
            self._job_order.insert(0, job_id)
            self._cancel_events[job_id] = cancel_event
            self._executor.submit(self._run_job, job_id, user, cancel_event)
            return job

    def _update_job(self, job_id: str, **kwargs) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            for key, value in kwargs.items():
                if hasattr(job, key):
                    setattr(job, key, value)
            job.updated_at = time.time()

    def _run_job(self, job_id: str, user: User, cancel_event: threading.Event) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return
            is_audiobook = job.audiobook
            product_id = job.product_id

        if cancel_event.is_set():
            self._update_job(job_id, status="cancelled", message="Cancelled")
            return

        acquired_ab = False
        try:
            if is_audiobook:
                self._audiobook_sem.acquire()
                acquired_ab = True
                if cancel_event.is_set():
                    self._update_job(job_id, status="cancelled", message="Cancelled")
                    return

            self._update_job(
                job_id,
                status="downloading",
                percent=0.0,
                message="Starting download...",
                error=None,
            )

            prefs = Globals.Settings.Preferences
            output_dir = prefs.output_dir
            format_str = prefs.format_str
            tag_audiobooks = prefs.tag_audiobooks
            download_covers = prefs.download_covers

            def on_progress(info: dict) -> None:
                stage = info.get("stage", "downloading")
                status = "tagging" if stage == "tagging" else "downloading"
                updates = {"status": status}
                if info.get("percent") is not None:
                    updates["percent"] = float(info["percent"])
                if "message" in info:
                    updates["message"] = info["message"]
                elif stage == "downloading" and info.get("bytes_total"):
                    mb_done = info.get("bytes_downloaded", 0) / (1024 * 1024)
                    mb_total = info["bytes_total"] / (1024 * 1024)
                    updates["message"] = f"Downloading ({mb_done:.1f} / {mb_total:.1f} MB)"
                if "part" in info:
                    updates["part"] = info["part"]
                if "total_parts" in info:
                    updates["total_parts"] = info["total_parts"]
                self._update_job(job_id, **updates)

            cached_list = self.get_cached_book_list(user.UserKey)
            output_path = actions.GetBookOrBooks(
                user,
                output_dir,
                formatStr=format_str,
                productId=product_id,
                includePreviews=prefs.include_previews,
                progress_cb=on_progress,
                cancel_event=cancel_event,
                tagAudiobooks=tag_audiobooks,
                downloadCovers=download_covers,
                bookList=cached_list,
            )

            self._update_job(
                job_id,
                status="completed",
                percent=100.0,
                message="Download complete",
                output_path=output_path,
                error=None,
            )
        except DownloadCancelledException:
            self._update_job(job_id, status="cancelled", message="Cancelled")
        except Exception as err:
            self._update_job(
                job_id,
                status="failed",
                message="Download failed",
                error=str(err),
            )
        finally:
            if acquired_ab:
                self._audiobook_sem.release()

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            event = self._cancel_events.get(job_id)
            job = self._jobs.get(job_id)
            if not event or not job:
                return False
            event.set()
            if job.status == "queued":
                job.status = "cancelled"
                job.message = "Cancelled"
                job.updated_at = time.time()
            else:
                job.message = "Cancelling..."
                job.updated_at = time.time()
            return True

    def retry(self, job_id: str) -> Optional[DownloadJob]:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or job.status not in ("failed", "cancelled"):
                return None
            user = Globals.Settings.UserList.getUser(job.user_key)
            if not user:
                return None
            cancel_event = threading.Event()
            self._cancel_events[job_id] = cancel_event
            job.status = "queued"
            job.percent = 0.0
            job.message = "Waiting in queue..."
            job.error = None
            job.part = None
            job.total_parts = None
            job.updated_at = time.time()
            self._executor.submit(self._run_job, job_id, user, cancel_event)
            return job

    def clear_finished(self) -> int:
        with self._lock:
            removed = 0
            new_order = []
            for jid in self._job_order:
                job = self._jobs[jid]
                if job.status in ("completed", "failed", "cancelled"):
                    del self._jobs[jid]
                    self._cancel_events.pop(jid, None)
                    removed += 1
                else:
                    new_order.append(jid)
            self._job_order = new_order
            return removed

    def list_jobs(self) -> List[dict]:
        with self._lock:
            return [self._jobs[jid].to_dict() for jid in self._job_order if jid in self._jobs]

    def get_job_status_by_product(self) -> Dict[str, dict]:
        """Return the latest job dict keyed by 'user_key:product_id'."""
        with self._lock:
            mapping: Dict[str, dict] = {}
            for jid in self._job_order:
                job = self._jobs[jid]
                key = f"{job.user_key}:{job.product_id}"
                if key not in mapping:
                    mapping[key] = job.to_dict()
            return mapping

    def shutdown(self) -> None:
        with self._lock:
            for event in self._cancel_events.values():
                event.set()
        self._executor.shutdown(wait=False, cancel_futures=True)
