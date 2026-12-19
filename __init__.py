import time
import logging
import threading
import comfy.model_management as mm
from server import PromptServer

class AnyType(str):
    def __ne__(self, __value: object) -> bool:
        return False

any_type = AnyType("*")

MODE_FULL_PURGE = "Full Purge (VRAM + RAM)"
MODE_OFFLOAD_RAM = "Offload to RAM (Keep in RAM)"
MODE_CACHE_ONLY = "OFF (Cache Only / Keep in VRAM)"


# --- Offload to RAM with dynamic VRAM ---------------------------------------
# With dynamic VRAM, ComfyUI's unload_all_models() detaches every model, which
# also releases the pinned RAM copy of the weights, so the next prompt has to
# read them from disk again. When this node asks for "Offload to RAM", the
# wrapper below frees only the VRAM side of dynamic models and keeps them (and
# their RAM copy) loaded. Non-dynamic models, Full Purge and every other caller
# of unload_all_models() keep ComfyUI's default behaviour.
#
# The wrapper is called by ComfyUI's prompt worker when it handles the
# "unload_models" flag, which only happens while no prompt is running.

_MB = 1024 * 1024
_keep_ram_lock = threading.Lock()
_keep_ram_requested = False
_warned = set()
_logged_once = set()

# Messages come from the timer thread and from ComfyUI's prompt worker.
# logging writes each message as one line, so they never run together.
_logger = logging.getLogger("PurgeVRAM")


def _log(message):
    _logger.info(f"[PurgeVRAM] {message}")


def _warn_once(key, message):
    if key in _warned:
        return
    _warned.add(key)
    _logger.warning(f"[PurgeVRAM] {message}")


def _log_once(key, message):
    if key in _logged_once:
        return
    _logged_once.add(key)
    _log(message)


def _set_keep_ram(value):
    global _keep_ram_requested
    with _keep_ram_lock:
        _keep_ram_requested = value


def _consume_keep_ram():
    global _keep_ram_requested
    with _keep_ram_lock:
        value = _keep_ram_requested
        _keep_ram_requested = False
        return value


def _is_dynamic(loaded_model):
    try:
        if loaded_model.is_dead():
            return False
        return bool(loaded_model.model.is_dynamic())
    except Exception:
        return False


def _offload_keep_ram():
    """Frees VRAM but keeps dynamic VRAM models loaded with their RAM copy.

    Returns False when there is nothing to do this way (no dynamic VRAM
    models), so the caller falls back to ComfyUI's default unload.
    """
    for name in ("current_loaded_models", "free_memory", "get_all_torch_devices", "soft_empty_cache"):
        if not hasattr(mm, name):
            raise RuntimeError(f"comfy.model_management.{name} not found")

    dynamic = [lm for lm in list(mm.current_loaded_models) if _is_dynamic(lm)]
    if not dynamic:
        return False

    vram_freed = 0
    ram_kept = 0
    for lm in dynamic:
        patcher = lm.model
        vram_freed += patcher.partially_unload(patcher.offload_device, 1e30) or 0
        loaded_ram_size = getattr(patcher, "loaded_ram_size", None)
        if callable(loaded_ram_size):
            ram_kept += loaded_ram_size() or 0

    # Models that are not dynamic are unloaded exactly as ComfyUI would.
    for device in mm.get_all_torch_devices():
        mm.free_memory(1e30, device, keep_loaded=dynamic)

    mm.soft_empty_cache()
    _log(f"Offload to RAM (dynamic VRAM): freed {vram_freed / _MB:.1f} MB of VRAM "
         f"from {len(dynamic)} model(s), kept {ram_kept / _MB:.1f} MB in RAM.")
    return True


def _make_unload_all_models_wrapper(original):
    def unload_all_models(*args, **kwargs):
        if _consume_keep_ram():
            try:
                if _offload_keep_ram():
                    return None
                _log_once("no_dynamic",
                          "Offload to RAM: no dynamic VRAM models loaded, using ComfyUI's default unload. "
                          "(This message is shown once.)")
            except Exception as e:
                _warn_once("offload_keep_ram",
                           f"Offload to RAM for dynamic VRAM failed ({e}). Falling back to ComfyUI's default unload. "
                           "Models will have to be loaded from disk again.")
        return original(*args, **kwargs)

    unload_all_models._purgevram_original = original
    return unload_all_models


def _install_unload_wrapper():
    current = getattr(mm, "unload_all_models", None)
    if current is None:
        _warn_once("install", "comfy.model_management.unload_all_models not found. "
                              "Offload to RAM will use ComfyUI's default behaviour.")
        return
    original = getattr(current, "_purgevram_original", current)
    mm.unload_all_models = _make_unload_all_models_wrapper(original)


_install_unload_wrapper()


class PurgeVRAMNode:
    _timer = None
    _generation = 0
    _lock = threading.Lock()

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "anything": (any_type, {}),
            },
            "optional": {
                "delay_seconds": ("FLOAT", {
                    "default": 3.0,
                    "min": 0.0,
                    "max": 3600.0,
                    "step": 1.0
                }),
                "purge_mode": ([
                    MODE_FULL_PURGE,
                    MODE_OFFLOAD_RAM,
                    MODE_CACHE_ONLY
                ], {"default": MODE_FULL_PURGE}),
                "notify_ui": ("BOOLEAN", {"default": True}),
            }
        }

    RETURN_TYPES = (any_type,)
    RETURN_NAMES = ("output",)
    FUNCTION = "purge"
    CATEGORY = "utils"
    OUTPUT_NODE = True

    @classmethod
    def IS_CHANGED(cls, **kwargs):
        return time.time()

    @classmethod
    def _send_notification(cls, message, notify_ui):
        if not notify_ui:
            return
        try:
            PromptServer.instance.send_sync("purge_vram_status", {"message": message})
        except Exception:
            pass

    @classmethod
    def _request_purge(cls, queue, purge_mode):
        """Asks ComfyUI's prompt worker to unload models. Call with queue.mutex held."""
        if purge_mode == MODE_FULL_PURGE:
            _set_keep_ram(False)
        else:
            # A Full Purge that is still waiting to be handled wins over Offload to RAM.
            pending = getattr(queue, "flags", {}) or {}
            _set_keep_ram(not pending.get("free_memory", False))
        queue.set_flag("unload_models", True)
        if purge_mode == MODE_FULL_PURGE:
            queue.set_flag("free_memory", True)

    @classmethod
    def _execute_purge(cls, generation, delay_seconds, purge_mode, notify_ui):
        with cls._lock:
            if generation != cls._generation:
                return
            try:
                queue = PromptServer.instance.prompt_queue
                with queue.mutex:
                    busy = bool(queue.currently_running or queue.queue)
                    if not busy and purge_mode != MODE_CACHE_ONLY:
                        cls._request_purge(queue, purge_mode)

                if busy:
                    _log(f"ComfyUI is busy. Postponing purge for {delay_seconds}s...")
                    cls._schedule_timer_unlocked(delay_seconds, purge_mode, notify_ui)
                    return

                cls._timer = None
                if purge_mode == MODE_CACHE_ONLY:
                    mm.soft_empty_cache()
                    message = "Unused VRAM cache cleaned (Models kept in VRAM)."
                else:
                    message = f"Purge requested: {purge_mode}"
                _log(message)
                cls._send_notification(message, notify_ui)
            except Exception as e:
                _logger.error(f"[PurgeVRAM] Error during purge: {e}")

    @classmethod
    def _cancel_timer_unlocked(cls):
        cls._generation += 1
        if cls._timer is not None:
            cls._timer.cancel()
            cls._timer = None

    @classmethod
    def _schedule_timer_unlocked(cls, delay_seconds, purge_mode, notify_ui):
        cls._cancel_timer_unlocked()
        cls._timer = threading.Timer(
            delay_seconds,
            cls._execute_purge,
            args=[cls._generation, delay_seconds, purge_mode, notify_ui],
        )
        cls._timer.daemon = True
        cls._timer.start()

    def purge(self, anything, delay_seconds=3.0, purge_mode=MODE_FULL_PURGE, notify_ui=True):
        cls = type(self)
        with cls._lock:
            if delay_seconds > 0:
                cls._schedule_timer_unlocked(delay_seconds, purge_mode, notify_ui)
                _log(f"Scheduled ({purge_mode}) in {delay_seconds} seconds.")
            else:
                cls._cancel_timer_unlocked()
                if purge_mode == MODE_CACHE_ONLY:
                    mm.soft_empty_cache()
                    message = "Immediate: unused VRAM cache cleaned (Models kept in VRAM)."
                else:
                    # Never unload while a prompt is running. The prompt worker
                    # handles the request once no prompt is running.
                    queue = PromptServer.instance.prompt_queue
                    with queue.mutex:
                        cls._request_purge(queue, purge_mode)
                    message = f"Purge requested (runs after the current prompt): {purge_mode}"
                _log(message)
                cls._send_notification(message, notify_ui)

        return (anything,)

NODE_CLASS_MAPPINGS = {
    "PurgeVRAMNode": PurgeVRAMNode
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "PurgeVRAMNode": "Purge VRAM (Delayed)"
}

WEB_DIRECTORY = "./web"

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
