"""Refresh Codex evaluations for this computer and signed-in Agent devices."""
import logging
import threading

from . import local_automation_review as review

INTERVAL = 30
_stop = threading.Event()
_thread = None
_scan_lock = threading.Lock()


def check_once():
    with _scan_lock:
        review.assess()


def check_client_once(host_id):
    from . import local_automation_clients
    with _scan_lock:
        review.assess(data=local_automation_clients.snapshot(host_id))


def _loop():
    while not _stop.is_set():
        try:
            check_once()
        except Exception:
            logging.getLogger(__name__).warning("Codex 后台检查暂时失败，稍后自动重试")
        _stop.wait(INTERVAL)


def start():
    global _thread
    if _thread and _thread.is_alive():
        return
    review.startup()
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="local-automation-monitor", daemon=True)
    _thread.start()


def stop():
    global _thread
    _stop.set()
    if _thread:
        _thread.join()
        _thread = None
    review.shutdown()
